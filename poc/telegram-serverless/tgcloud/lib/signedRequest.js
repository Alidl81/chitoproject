export const POC_PATH = '/internal/telegram/update';
export const POC_CONTENT_TYPE = 'application/json';

function toHex(bytes) {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function fromHex(hex) {
  if (!/^(?:[0-9a-f]{2})+$/i.test(hex)) throw new TypeError('invalid key encoding');
  return Uint8Array.from(hex.match(/.{2}/g), (pair) => Number.parseInt(pair, 16));
}

export function canonicalRequest({ keyId, timestamp, nonce, updateId, method, path, contentType, bodyDigest }) {
  return [
    'chito-telegram-hmac-v1',
    keyId,
    timestamp,
    nonce,
    updateId,
    method,
    path,
    contentType,
    bodyDigest,
  ].join('\n');
}

export async function buildSignedRequest({ updateId, keyId, keyHex, nowSeconds = Math.floor(Date.now() / 1000) }) {
  const cryptoApi = globalThis.crypto;
  if (!cryptoApi?.subtle || typeof cryptoApi.getRandomValues !== 'function' || typeof TextEncoder !== 'function') {
    throw new Error('required cryptography APIs unavailable');
  }

  const body = new TextEncoder().encode(JSON.stringify({ update_id: updateId, phase1_poc: true }));
  const digest = new Uint8Array(await cryptoApi.subtle.digest('SHA-256', body));
  const bodyDigest = toHex(digest);
  const nonceBytes = new Uint8Array(16);
  cryptoApi.getRandomValues(nonceBytes);
  const nonce = toHex(nonceBytes);
  const timestamp = String(nowSeconds);
  const updateIdText = String(updateId);
  const method = 'POST';
  const path = POC_PATH;
  const contentType = POC_CONTENT_TYPE;
  const canonical = canonicalRequest({
    keyId,
    timestamp,
    nonce,
    updateId: updateIdText,
    method,
    path,
    contentType,
    bodyDigest,
  });

  const key = await cryptoApi.subtle.importKey(
    'raw',
    fromHex(keyHex),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  );
  const signature = new Uint8Array(await cryptoApi.subtle.sign('HMAC', key, new TextEncoder().encode(canonical)));

  return {
    method,
    headers: {
      'content-type': contentType,
      'x-chito-key-id': keyId,
      'x-chito-timestamp': timestamp,
      'x-chito-nonce': nonce,
      'x-chito-update-id': updateIdText,
      'x-chito-content-sha256': bodyDigest,
      'x-chito-signature': toHex(signature),
    },
    body,
  };
}
