import assert from 'node:assert/strict';
import { test } from 'node:test';
import { provisionInitialKey, ProvisioningError } from '../tgcloud/lib/provisionKey.js';

class MemoryKv {
  values = new Map();
  counters = new Map();

  async incr(key, delta) {
    const value = (this.counters.get(key) ?? 0) + delta;
    this.counters.set(key, value);
    return value;
  }

  async compareAndSwap(key, expected, value) {
    if (expected === null && !this.values.has(key)) {
      this.values.set(key, value);
      return { ok: true, value };
    }
    return { ok: false, value: this.values.get(key) ?? null };
  }
}

const base = {
  ownerTelegramId: 424242,
  keyRecordName: 'phase1:poc:hmac-keyring',
  denialPrefix: 'phase1:poc:provision-denied:',
};
const testKey = 'ab'.repeat(32);

test('rejects calls without platform-verified user identity', async () => {
  const kv = new MemoryKv();
  await assert.rejects(
    provisionInitialKey({ ...base, input: { keyId: 'dev-1', keyHex: testKey }, ctx: {}, kv }),
    (error) => error instanceof ProvisioningError && error.code === 'verified_user_required',
  );
});

test('rejects and counts repeated non-owner provisioning attempts', async () => {
  const kv = new MemoryKv();
  const args = {
    ...base,
    input: { keyId: 'dev-1', keyHex: testKey },
    ctx: { initData: { user: { id: 777777 } } },
    kv,
  };
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await assert.rejects(
      provisionInitialKey(args),
      (error) => error instanceof ProvisioningError && error.code === 'owner_only',
    );
  }
  assert.equal(kv.counters.get(`${base.denialPrefix}777777`), 2);
  assert.equal(kv.values.has(base.keyRecordName), false);
});

test('stores an owner-provisioned key server-side and returns only its key ID', async () => {
  const kv = new MemoryKv();
  const result = await provisionInitialKey({
    ...base,
    input: { keyId: 'dev-1', keyHex: testKey },
    ctx: { initData: { user: { id: base.ownerTelegramId } } },
    kv,
  });
  assert.deepEqual(result, { ok: true, keyId: 'dev-1' });
  assert.equal(JSON.stringify(result).includes(testKey), false);
  assert.deepEqual(kv.values.get(base.keyRecordName), {
    active: { keyId: 'dev-1', keyHex: testKey },
    previous: null,
    version: 1,
  });
});

test('rejects a second owner provisioning attempt without replacing the first key', async () => {
  const kv = new MemoryKv();
  const args = {
    ...base,
    input: { keyId: 'dev-1', keyHex: testKey },
    ctx: { initData: { user: { id: base.ownerTelegramId } } },
    kv,
  };
  await provisionInitialKey(args);
  const original = kv.values.get(base.keyRecordName);
  await assert.rejects(
    provisionInitialKey({ ...args, input: { keyId: 'dev-2', keyHex: 'cd'.repeat(32) } }),
    (error) => error instanceof ProvisioningError && error.code === 'already_provisioned',
  );
  assert.equal(kv.values.get(base.keyRecordName), original);
});

test('fails closed on malformed key material', async () => {
  const kv = new MemoryKv();
  await assert.rejects(
    provisionInitialKey({
      ...base,
      input: { keyId: 'dev-1', keyHex: 'not-a-key' },
      ctx: { initData: { user: { id: base.ownerTelegramId } } },
      kv,
    }),
    (error) => error instanceof ProvisioningError && error.code === 'invalid_key_material',
  );
  assert.equal(kv.values.has(base.keyRecordName), false);
});
