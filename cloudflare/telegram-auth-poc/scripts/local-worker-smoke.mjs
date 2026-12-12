import assert from 'node:assert/strict';
import { randomBytes, webcrypto } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { canonicalRequest, POC_PATH } from '../src/protocol.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const devVarsPath = path.join(root, '.dev.vars');
const argument = process.argv[2];

if (argument === '--prepare') {
  try {
    await readFile(devVarsPath);
    throw new Error('an ignored .dev.vars file already exists; remove it before preparing a fresh key');
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  const keyHex = randomBytes(32).toString('hex');
  await writeFile(devVarsPath, `HMAC_CURRENT_KEY_HEX=${keyHex}\n`, { mode: 0o600, flag: 'wx' });
  process.stdout.write('Ephemeral local Worker key prepared in ignored .dev.vars; key material was not printed.\n');
  process.exit(0);
}

const devVars = await readFile(devVarsPath, 'utf8');
const keyLine = devVars.split(/\r?\n/).find((line) => line.startsWith('HMAC_CURRENT_KEY_HEX='));
const keyHex = keyLine?.slice('HMAC_CURRENT_KEY_HEX='.length);
assert.match(keyHex ?? '', /^(?:[0-9a-f]{2}){32,64}$/i, 'missing local development key');

const updateId = Date.now();
const timestamp = String(Math.floor(Date.now() / 1000));
const nonce = randomBytes(16).toString('hex');
const keyId = 'phase1-current';
const bodyBytes = new TextEncoder().encode(JSON.stringify({ update_id: updateId, phase1_poc: true }));
const digest = Buffer.from(await webcrypto.subtle.digest('SHA-256', bodyBytes)).toString('hex');
const canonical = canonicalRequest({
  keyId,
  timestamp,
  nonce,
  updateId: String(updateId),
  method: 'POST',
  path: POC_PATH,
  contentType: 'application/json',
  bodyDigest: digest,
});
const cryptoKey = await webcrypto.subtle.importKey(
  'raw',
  Buffer.from(keyHex, 'hex'),
  { name: 'HMAC', hash: 'SHA-256' },
  false,
  ['sign'],
);
const signature = Buffer.from(
  await webcrypto.subtle.sign('HMAC', cryptoKey, new TextEncoder().encode(canonical)),
).toString('hex');
const headers = {
  'content-type': 'application/json',
  'x-chito-key-id': keyId,
  'x-chito-timestamp': timestamp,
  'x-chito-nonce': nonce,
  'x-chito-update-id': String(updateId),
  'x-chito-content-sha256': digest,
  'x-chito-signature': signature,
};
const baseUrl = process.env.POC_WORKER_URL ?? 'http://127.0.0.1:8787';
const url = `${baseUrl.replace(/\/$/, '')}${POC_PATH}`;

const first = await fetch(url, { method: 'POST', headers, body: bodyBytes });
const firstBody = await first.json();
assert.equal(first.status, 200, 'local Worker should accept a valid HMAC');
assert.deepEqual(firstBody, { ok: true, update_id: updateId });

const replay = await fetch(url, { method: 'POST', headers, body: bodyBytes });
const replayBody = await replay.json();
assert.equal(replay.status, 409, 'local SQLite Durable Object replay store should reject the duplicate request');
assert.deepEqual(replayBody, { ok: false, code: 'replay_rejected' });

process.stdout.write('Worker accepted one signed request and rejected its replay; no key or request content was printed.\n');
