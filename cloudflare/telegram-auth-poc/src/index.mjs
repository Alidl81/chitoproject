import { DurableObject } from 'cloudflare:workers';
import { canonicalRequest, CONTENT_TYPE, POC_PATH } from './protocol.mjs';

const MAX_BODY_BYTES = 64 * 1024;
const MAX_AGE_SECONDS = 300;
const FUTURE_SKEW_SECONDS = 60;
const REPLAY_TTL_SECONDS = 900;

export class Probe extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    ctx.storage.sql.exec(`
      CREATE TABLE IF NOT EXISTS replay_claims (
        nonce TEXT PRIMARY KEY,
        update_id TEXT NOT NULL UNIQUE,
        expires_at INTEGER NOT NULL
      );
    `);
    ctx.storage.sql.exec('CREATE INDEX IF NOT EXISTS replay_claims_expiry_idx ON replay_claims(expires_at)');
  }

  async ping(nonce, updateId, nowSeconds) {
    if (
      typeof nonce !== 'string' || !/^[0-9a-f]{32,64}$/.test(nonce) ||
      typeof updateId !== 'string' || !/^(0|[1-9][0-9]{0,15})$/.test(updateId) ||
      !Number.isSafeInteger(nowSeconds)
    ) return false;

    return this.ctx.storage.transactionSync(() => {
      this.ctx.storage.sql.exec('DELETE FROM replay_claims WHERE expires_at <= ?', nowSeconds);
      const prior = this.ctx.storage.sql
        .exec('SELECT 1 FROM replay_claims WHERE nonce = ? OR update_id = ? LIMIT 1', nonce, updateId)
        .toArray();
      if (prior.length > 0) return false;

      this.ctx.storage.sql.exec(
        'INSERT INTO replay_claims (nonce, update_id, expires_at) VALUES (?, ?, ?)',
        nonce,
        updateId,
        nowSeconds + REPLAY_TTL_SECONDS,
      );
      return true;
    });
  }

}

function json(status, payload) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'no-store',
      'x-content-type-options': 'nosniff',
    },
  });
}

function hexToBytes(value) {
  if (typeof value !== 'string' || value.length % 2 !== 0 || !/^[0-9a-f]+$/i.test(value)) return null;
  return Uint8Array.from(value.match(/.{2}/g), (pair) => Number.parseInt(pair, 16));
}

function bytesToHex(bytes) {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function configuredKey(env, keyId) {
  if (keyId === env.HMAC_CURRENT_KEY_ID) return env.HMAC_CURRENT_KEY_HEX;
  if (keyId === env.HMAC_PREVIOUS_KEY_ID && env.HMAC_PREVIOUS_KEY_ID) return env.HMAC_PREVIOUS_KEY_HEX;
  return null;
}

async function readLimitedBody(request) {
  const declared = request.headers.get('content-length');
  if (declared !== null) {
    if (!/^\d+$/.test(declared)) return { error: 400 };
    if (Number(declared) > MAX_BODY_BYTES) return { error: 413 };
  }

  if (!request.body) return { bytes: new Uint8Array() };
  const reader = request.body.getReader();
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_BODY_BYTES) {
        await reader.cancel();
        return { error: 413 };
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }

  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return { bytes };
}

function readAuthHeaders(request) {
  const headers = request.headers;
  const values = {
    keyId: headers.get('x-chito-key-id'),
    timestamp: headers.get('x-chito-timestamp'),
    nonce: headers.get('x-chito-nonce'),
    updateId: headers.get('x-chito-update-id'),
    bodyDigest: headers.get('x-chito-content-sha256'),
    signature: headers.get('x-chito-signature'),
  };
  if (Object.values(values).some((value) => value === null)) return null;
  if (!/^[A-Za-z0-9._-]{1,32}$/.test(values.keyId)) return null;
  if (!/^(0|[1-9][0-9]{0,11})$/.test(values.timestamp)) return null;
  if (!/^[0-9a-f]{32,64}$/.test(values.nonce) || values.nonce.length % 2 !== 0) return null;
  if (!/^(0|[1-9][0-9]{0,15})$/.test(values.updateId)) return null;
  if (!/^[0-9a-f]{64}$/.test(values.bodyDigest)) return null;
  if (!/^[0-9a-f]{64}$/.test(values.signature)) return null;
  return values;
}

async function verifySignature(auth, env, bodyBytes) {
  const keyHex = configuredKey(env, auth.keyId);
  const keyBytes = hexToBytes(keyHex);
  const signatureBytes = hexToBytes(auth.signature);
  if (!keyBytes || keyBytes.byteLength < 32 || !signatureBytes) return false;

  const digestBytes = new Uint8Array(await crypto.subtle.digest('SHA-256', bodyBytes));
  const bodyDigest = bytesToHex(digestBytes);
  if (bodyDigest !== auth.bodyDigest) return false;

  const canonical = canonicalRequest({
    keyId: auth.keyId,
    timestamp: auth.timestamp,
    nonce: auth.nonce,
    updateId: auth.updateId,
    method: 'POST',
    path: POC_PATH,
    contentType: CONTENT_TYPE,
    bodyDigest,
  });
  const key = await crypto.subtle.importKey(
    'raw',
    keyBytes,
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['verify'],
  );
  return crypto.subtle.verify('HMAC', key, signatureBytes, new TextEncoder().encode(canonical));
}

async function claimReplay(env, nonce, updateId, nowSeconds) {
  if (!env.PROBE) throw new Error('replay store unavailable');
  const stub = env.PROBE.getByName('phase1-telegram-auth-global');
  const claimed = await stub.ping(nonce, updateId, nowSeconds);
  if (typeof claimed !== 'boolean') throw new Error('invalid replay store response');
  return claimed;
}

export default {
  async fetch(request, env) {
    if (request.method !== 'POST') return json(405, { ok: false, code: 'method_not_allowed' });
    const url = new URL(request.url);
    if (url.pathname !== POC_PATH || url.search !== '') return json(404, { ok: false, code: 'not_found' });
    if (request.headers.get('content-type')?.trim().toLowerCase() !== CONTENT_TYPE) {
      return json(415, { ok: false, code: 'unsupported_media_type' });
    }

    const body = await readLimitedBody(request);
    if (body.error) return json(body.error, { ok: false, code: 'invalid_body' });
    const auth = readAuthHeaders(request);
    if (!auth) return json(401, { ok: false, code: 'unauthorized' });

    const nowSeconds = Math.floor(Date.now() / 1000);
    const timestamp = Number(auth.timestamp);
    if (!Number.isSafeInteger(timestamp) || timestamp < nowSeconds - MAX_AGE_SECONDS || timestamp > nowSeconds + FUTURE_SKEW_SECONDS) {
      return json(401, { ok: false, code: 'unauthorized' });
    }

    let validSignature = false;
    try {
      validSignature = await verifySignature(auth, env, body.bytes);
    } catch {
      validSignature = false;
    }
    if (!validSignature) return json(401, { ok: false, code: 'unauthorized' });

    let payload;
    try {
      payload = JSON.parse(new TextDecoder().decode(body.bytes));
    } catch {
      return json(400, { ok: false, code: 'invalid_body' });
    }
    if (!Number.isSafeInteger(payload?.update_id) || String(payload.update_id) !== auth.updateId || payload.phase1_poc !== true) {
      return json(400, { ok: false, code: 'update_mismatch' });
    }

    let claimed;
    try {
      claimed = await claimReplay(env, auth.nonce, auth.updateId, nowSeconds);
    } catch {
      return json(503, { ok: false, code: 'replay_store_unavailable' });
    }
    if (!claimed) return json(409, { ok: false, code: 'replay_rejected' });

    return json(200, { ok: true, update_id: payload.update_id });
  },
};
