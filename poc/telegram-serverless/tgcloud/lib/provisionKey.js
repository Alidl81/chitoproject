export const MIN_KEY_BYTES = 32;
export const MAX_KEY_BYTES = 64;

export class ProvisioningError extends Error {
  constructor(code) {
    super(code);
    this.name = 'ProvisioningError';
    this.code = code;
  }
}

function validKeyHex(value) {
  return (
    typeof value === 'string' &&
    value.length >= MIN_KEY_BYTES * 2 &&
    value.length <= MAX_KEY_BYTES * 2 &&
    value.length % 2 === 0 &&
    /^[0-9a-f]+$/i.test(value)
  );
}

function validKeyId(value) {
  return typeof value === 'string' && /^[A-Za-z0-9._-]{1,32}$/.test(value);
}

export async function provisionInitialKey({ input, ctx, kv, ownerTelegramId, keyRecordName, denialPrefix }) {
  const userId = ctx?.initData?.user?.id;
  if (!Number.isSafeInteger(userId) || userId < 1) {
    throw new ProvisioningError('verified_user_required');
  }

  if (String(userId) !== String(ownerTelegramId)) {
    try {
      await kv.incr(`${denialPrefix}${userId}`, 1, { ttl: 86400 });
    } catch {
      // The endpoint still fails closed if denial accounting is unavailable.
    }
    throw new ProvisioningError('owner_only');
  }

  if (!validKeyId(input?.keyId) || !validKeyHex(input?.keyHex)) {
    throw new ProvisioningError('invalid_key_material');
  }

  const keyRecord = {
    active: { keyId: input.keyId, keyHex: input.keyHex.toLowerCase() },
    previous: null,
    version: 1,
  };

  // compareAndSwap(null, ...) makes the initial provision one-time even if two
  // owner requests arrive concurrently. The secret is never returned.
  const result = await kv.compareAndSwap(keyRecordName, null, keyRecord);
  if (!result?.ok) throw new ProvisioningError('already_provisioned');

  return { ok: true, keyId: input.keyId };
}
