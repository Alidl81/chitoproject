import { EndpointError, kv } from 'sdk';
import { OWNER_TG_ID, POC_DENIAL_PREFIX, POC_KEY_RECORD } from '../lib/pocConfig.js';
import { provisionInitialKey, ProvisioningError } from '../lib/provisionKey.js';

export default async function (input, ctx) {
  try {
    return await provisionInitialKey({
      input,
      ctx,
      kv,
      ownerTelegramId: OWNER_TG_ID,
      keyRecordName: POC_KEY_RECORD,
      denialPrefix: POC_DENIAL_PREFIX,
    });
  } catch (error) {
    const code = error instanceof ProvisioningError ? error.code : 'provisioning_unavailable';
    throw new EndpointError('Provisioning rejected', { code });
  }
}
