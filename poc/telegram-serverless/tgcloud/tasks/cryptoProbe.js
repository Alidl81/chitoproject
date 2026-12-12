const EXPECTED_RFC4231_CASE_1 = 'b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7';

function toHex(bytes) {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

export default async function () {
  const cryptoApi = globalThis.crypto;
  const result = {
    globalThisCrypto: Boolean(cryptoApi),
    subtle: Boolean(cryptoApi?.subtle),
    importKey: false,
    sign: false,
    getRandomValues: false,
    textEncoder: typeof TextEncoder === 'function',
    hmacSha256Rfc4231Case1: false,
  };

  if (typeof cryptoApi?.getRandomValues === 'function') {
    try {
      const sample = new Uint8Array(32);
      cryptoApi.getRandomValues(sample);
      result.getRandomValues = sample.length === 32;
    } catch {
      result.getRandomValues = false;
    }
  }

  if (!result.subtle || !result.textEncoder) {
    console.info('phase1_crypto_probe', result);
    return result;
  }

  try {
    // RFC 4231 test case 1. This public test vector is not a credential.
    const testKey = new Uint8Array(20).fill(0x0b);
    const testMessage = new TextEncoder().encode('Hi There');
    const imported = await cryptoApi.subtle.importKey(
      'raw',
      testKey,
      { name: 'HMAC', hash: 'SHA-256' },
      false,
      ['sign'],
    );
    result.importKey = true;
    const signature = new Uint8Array(await cryptoApi.subtle.sign('HMAC', imported, testMessage));
    result.sign = true;
    result.hmacSha256Rfc4231Case1 = toHex(signature) === EXPECTED_RFC4231_CASE_1;
  } catch {
    // Do not log implementation exceptions or any key bytes.
  }

  console.info('phase1_crypto_probe', result);
  return result;
}
