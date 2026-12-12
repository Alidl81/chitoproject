// Development-only probe. It forwards only the update ID and a fixed marker;
// message text, chat IDs, and other user content are never sent to the Worker.
import { api, fetch, kv } from 'sdk';
import { buildSignedRequest } from '../lib/signedRequest.js';
import { POC_KEY_RECORD, POC_WORKER_URL } from '../lib/pocConfig.js';

export default async function (message, ctx) {
  const updateId = ctx?.update?.update_id;
  if (!Number.isSafeInteger(updateId) || updateId < 0) {
    console.warn('phase1_poc_rejected_update_shape');
    return;
  }

  const record = await kv.get(POC_KEY_RECORD, { consistent: true });
  if (!record?.active?.keyHex || !record?.active?.keyId) {
    console.warn('phase1_poc_key_not_provisioned');
    return;
  }

  let response;
  try {
    const signed = await buildSignedRequest({
      updateId,
      keyId: record.active.keyId,
      keyHex: record.active.keyHex,
    });
    response = await fetch(POC_WORKER_URL, signed);
  } catch {
    console.warn('phase1_poc_request_failed');
    return;
  }

  if (!response.ok) {
    console.warn('phase1_poc_worker_rejected', { status: response.status });
    return;
  }

  const ack = await response.json();
  if (ack?.ok !== true || ack?.update_id !== updateId) {
    console.warn('phase1_poc_bad_ack');
    return;
  }

  console.info('phase1_poc_accepted');
  if (message?.chat?.id !== undefined) {
    await api.sendMessage({ chat_id: message.chat.id, text: 'Signed integration POC accepted.' });
  }
}
