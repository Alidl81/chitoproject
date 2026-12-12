// Public POC configuration only. This file must never contain a shared key.
// Set the dev bot owner's numeric Telegram ID and the non-production Worker URL.
export const OWNER_TG_ID = 0;
export const POC_WORKER_URL = 'https://replace-with-development-worker.invalid/internal/telegram/update';
export const POC_KEY_RECORD = 'phase1:poc:hmac-keyring';
export const POC_DENIAL_PREFIX = 'phase1:poc:provision-denied:';
