import assert from 'node:assert/strict';
import { randomBytes, webcrypto } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import worker from '../src/index.mjs';
import { canonicalRequest, POC_PATH } from '../src/protocol.mjs';

globalThis.crypto ??= webcrypto;

const MAX_BODY_BYTES = 64 * 1024;
const CONTENT_TYPE = 'application/json';

function hex(bytes) {
  return Buffer.from(bytes).toString('hex');
}

function makeReplayGuard() {
  const sqlite = new DatabaseSync(':memory:');
  sqlite.exec(`
    CREATE TABLE replay_claims (
      nonce TEXT PRIMARY KEY,
      update_id TEXT NOT NULL UNIQUE,
      expires_at INTEGER NOT NULL
    );
    CREATE INDEX replay_claims_expiry_idx ON replay_claims(expires_at);
  `);

  return {
    async ping(nonce, updateId, nowSeconds) {
      sqlite.exec('BEGIN IMMEDIATE');
      try {
        sqlite.prepare('DELETE FROM replay_claims WHERE expires_at <= ?').run(nowSeconds);
        const prior = sqlite
          .prepare('SELECT 1 FROM replay_claims WHERE nonce = ? OR update_id = ? LIMIT 1')
          .get(nonce, updateId);
        if (prior) {
          sqlite.exec('COMMIT');
          return false;
        }
        sqlite.prepare('INSERT INTO replay_claims (nonce, update_id, expires_at) VALUES (?, ?, ?)')
          .run(nonce, updateId, nowSeconds + 900);
        sqlite.exec('COMMIT');
        return true;
      } catch (error) {
        sqlite.exec('ROLLBACK');
        throw error;
      }
    },
    close() {
      sqlite.close();
    },
  };
}

function makeEnv({ currentId = 'dev-a', currentKey = randomBytes(32).toString('hex'), previousId = '', previousKey = '' } = {}) {
  const replayGuard = makeReplayGuard();
  return {
    PROBE: {
      getByName: () => replayGuard,
    },
    HMAC_CURRENT_KEY_ID: currentId,
    HMAC_CURRENT_KEY_HEX: currentKey,
    HMAC_PREVIOUS_KEY_ID: previousId,
    HMAC_PREVIOUS_KEY_HEX: previousKey,
    close: replayGuard.close,
  };
}

async function signedRequest({
  updateId = 1001,
  keyId = 'dev-a',
  keyHex,
  timestamp = Math.floor(Date.now() / 1000),
  nonce = randomBytes(16).toString('hex'),
  method = 'POST',
  path = POC_PATH,
  contentType = CONTENT_TYPE,
  body = JSON.stringify({ update_id: updateId, phase1_poc: true }),
} = {}) {
  const bodyBytes = new TextEncoder().encode(body);
  const digest = hex(await webcrypto.subtle.digest('SHA-256', bodyBytes));
  const canonical = canonicalRequest({
    keyId,
    timestamp: String(timestamp),
    nonce,
    updateId: String(updateId),
    method: 'POST',
    path: POC_PATH,
    contentType: CONTENT_TYPE,
    bodyDigest: digest,
  });
  const key = await webcrypto.subtle.importKey(
    'raw',
    Buffer.from(keyHex, 'hex'),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  );
  const signature = hex(await webcrypto.subtle.sign('HMAC', key, new TextEncoder().encode(canonical)));
  const headers = new Headers({
    'content-type': contentType,
    'x-chito-key-id': keyId,
    'x-chito-timestamp': String(timestamp),
    'x-chito-nonce': nonce,
    'x-chito-update-id': String(updateId),
    'x-chito-content-sha256': digest,
    'x-chito-signature': signature,
  });
  const request = new Request(`https://worker.example${path}`, {
    method,
    headers,
    body: method === 'GET' || method === 'HEAD' ? undefined : bodyBytes,
  });
  return { request, headers, bodyBytes, digest, signature };
}

async function send(env, request) {
  return worker.fetch(request, env);
}

test('accepts a correctly signed request and returns only a minimal acknowledgement', async () => {
  const env = makeEnv();
  const { request } = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX });
  const response = await send(env, request);
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { ok: true, update_id: 1001 });
  env.close();
});

test('rejects an incorrect HMAC signature', async () => {
  const env = makeEnv();
  const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX });
  signed.headers.set('x-chito-signature', '00'.repeat(32));
  const response = await send(env, new Request(signed.request, { headers: signed.headers }));
  assert.equal(response.status, 401);
  env.close();
});

test('rejects a missing signature', async () => {
  const env = makeEnv();
  const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX });
  signed.headers.delete('x-chito-signature');
  const response = await send(env, new Request(signed.request, { headers: signed.headers }));
  assert.equal(response.status, 401);
  env.close();
});

test('rejects expired and too-far-future timestamps', async (t) => {
  const env = makeEnv();
  for (const [label, offset] of [['expired', -301], ['future', 61]]) {
    await t.test(label, async () => {
      const { request } = await signedRequest({
        keyHex: env.HMAC_CURRENT_KEY_HEX,
        updateId: offset < 0 ? 1002 : 1003,
        timestamp: Math.floor(Date.now() / 1000) + offset,
      });
      const response = await send(env, request);
      assert.equal(response.status, 401);
    });
  }
  env.close();
});

test('rejects a duplicate nonce and a duplicate update ID', async (t) => {
  const env = makeEnv();
  await t.test('duplicate nonce', async () => {
    const nonce = randomBytes(16).toString('hex');
    const first = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, nonce, updateId: 1101 });
    const second = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, nonce, updateId: 1102 });
    assert.equal((await send(env, first.request)).status, 200);
    assert.equal((await send(env, second.request)).status, 409);
  });
  await t.test('duplicate update ID', async () => {
    const first = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1103 });
    const second = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1103 });
    assert.equal((await send(env, first.request)).status, 200);
    assert.equal((await send(env, second.request)).status, 409);
  });
  env.close();
});

test('rejects modified body and body digest', async (t) => {
  const env = makeEnv();
  await t.test('modified body', async () => {
    const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1201 });
    const tampered = new Request(signed.request.url, {
      method: 'POST',
      headers: signed.headers,
      body: JSON.stringify({ update_id: 1201, phase1_poc: false }),
    });
    assert.equal((await send(env, tampered)).status, 401);
  });
  await t.test('modified digest header', async () => {
    const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1202 });
    signed.headers.set('x-chito-content-sha256', 'ff'.repeat(32));
    assert.equal((await send(env, new Request(signed.request, { headers: signed.headers }))).status, 401);
  });
  env.close();
});

test('rejects a changed HTTP method, path, and query string', async (t) => {
  const env = makeEnv();
  await t.test('method', async () => {
    const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1301 });
    const request = new Request(`https://worker.example${POC_PATH}`, { method: 'GET', headers: signed.headers });
    assert.equal((await send(env, request)).status, 405);
  });
  await t.test('path', async () => {
    const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1302 });
    const request = new Request(`https://worker.example${POC_PATH}/other`, {
      method: 'POST',
      headers: signed.headers,
      body: signed.bodyBytes,
    });
    assert.equal((await send(env, request)).status, 404);
  });
  await t.test('query', async () => {
    const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1303 });
    const request = new Request(`https://worker.example${POC_PATH}?x=1`, {
      method: 'POST',
      headers: signed.headers,
      body: signed.bodyBytes,
    });
    assert.equal((await send(env, request)).status, 404);
  });
  env.close();
});

test('rejects unsupported content type, oversized bodies, and header/body update ID mismatch', async (t) => {
  const env = makeEnv();
  await t.test('content type', async () => {
    const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1401 });
    signed.headers.set('content-type', 'text/plain');
    const response = await send(env, new Request(signed.request, { headers: signed.headers }));
    assert.equal(response.status, 415);
  });
  await t.test('oversized body', async () => {
    const request = new Request(`https://worker.example${POC_PATH}`, {
      method: 'POST',
      headers: { 'content-type': CONTENT_TYPE, 'content-length': String(MAX_BODY_BYTES + 1) },
      body: 'x',
    });
    assert.equal((await send(env, request)).status, 413);
  });
  await t.test('update ID mismatch', async () => {
    const signed = await signedRequest({
      keyHex: env.HMAC_CURRENT_KEY_HEX,
      updateId: 1402,
      body: JSON.stringify({ update_id: 9999, phase1_poc: true }),
    });
    assert.equal((await send(env, signed.request)).status, 400);
  });
  env.close();
});

test('rejects a missing key and unknown key ID', async (t) => {
  const env = makeEnv();
  await t.test('missing configured key', async () => {
    const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, updateId: 1501 });
    const response = await send({ ...env, HMAC_CURRENT_KEY_HEX: undefined }, signed.request);
    assert.equal(response.status, 401);
  });
  await t.test('unknown key ID', async () => {
    const signed = await signedRequest({ keyHex: env.HMAC_CURRENT_KEY_HEX, keyId: 'unknown', updateId: 1502 });
    assert.equal((await send(env, signed.request)).status, 401);
  });
  env.close();
});

test('accepts current and previous keys during rotation, then rejects the retired key', async () => {
  const oldKey = randomBytes(32).toString('hex');
  const newKey = randomBytes(32).toString('hex');
  const env = makeEnv({ currentId: 'key-2', currentKey: newKey, previousId: 'key-1', previousKey: oldKey });

  const newSigned = await signedRequest({ keyId: 'key-2', keyHex: newKey, updateId: 1601 });
  assert.equal((await send(env, newSigned.request)).status, 200);
  const oldSigned = await signedRequest({ keyId: 'key-1', keyHex: oldKey, updateId: 1602 });
  assert.equal((await send(env, oldSigned.request)).status, 200);

  const retiredEnv = { ...env, HMAC_PREVIOUS_KEY_ID: '', HMAC_PREVIOUS_KEY_HEX: undefined };
  const retiredSigned = await signedRequest({ keyId: 'key-1', keyHex: oldKey, updateId: 1603 });
  assert.equal((await send(retiredEnv, retiredSigned.request)).status, 401);
  env.close();
});

test('does not echo key material in Worker responses', async () => {
  const env = makeEnv();
  const response = await send(env, new Request(`https://worker.example${POC_PATH}`, { method: 'GET' }));
  const body = await response.text();
  assert.equal(body.includes(env.HMAC_CURRENT_KEY_HEX), false);
  assert.equal(response.headers.get('cache-control'), 'no-store');
  env.close();
});
