export const POC_PATH = '/internal/telegram/update';
export const CONTENT_TYPE = 'application/json';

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
