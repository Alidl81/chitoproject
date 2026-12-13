# Serverless Cutover Runbook

**Current state: DO NOT CUT OVER.** The candidate Worker is disabled and does not implement business workflows. The main bot is currently in polling mode with an empty webhook URL. This runbook records the required safety sequence for a later approved cutover.

## Required gates

1. Port and test every existing Python customer, staff, admin, payment, receipt, archive, and file workflow. Keep the Python application as the source of truth until parity is reviewed.
2. Obtain an isolated development Telegram bot and test the actual deployed Worker with it. Do not use the main bot for destructive or incomplete tests while the VPS poller may be running.
3. Configure and verify the owner ID. The owner identity must be explicitly matched before any administrative action. Role checks must preserve `app/permissions.py` semantics.
4. Provision the manual card number and account-holder name with the non-echoing local script only after the Worker code that uses them is reviewed:

   ```powershell
   .\cloudflare\serverless-app\scripts\provision-owner-payment-secrets.ps1
   ```

   Do not send these values in chat, add them to `.env`, or store them in source. The script does not print the values. Verify that only `OWNER_TELEGRAM_ID`, `MANUAL_PAYMENT_CARD`, and `MANUAL_PAYMENT_HOLDER` were created as Worker Secrets.
5. Resolve R2 activation with explicit owner approval. Keep the bucket private, define hard application limits under the free allowance, and verify authenticated receipt upload and authorized file delivery. Do not enable a paid plan or accept overage without explicit approval.
6. Import historical DB rows and file objects only from a verified source. Use additive/idempotent import scripts, a manifest with row counts and file hashes, and a rollback plan. Never initialize over or delete the original database or files.
7. Test queue ordering, idempotency, retries, DLQ recovery, outbox reconciliation, owner-only actions, and the complete customer/payment/file flows with development accounts.
8. Confirm the VPS long-polling service can be stopped only at the agreed cutover moment. Telegram long polling and webhook delivery cannot run for the same bot at the same time.

## Webhook cutover safety

Immediately before any future `setWebhook` call:

- Verify the selected bot with `getMe` and compare the bot ID to the expected owner-configured ID.
- Save a sanitized `getWebhookInfo` snapshot outside Git with `url`, `allowed_updates`, `pending_update_count`, `max_connections`, and `ip_address` if present. The Bot API does not return the existing `secret_token`. If the existing webhook URL is nonempty and its secret is not locally known, stop; a safe rollback cannot be guaranteed.
- Preserve the pending update queue. Never set `drop_pending_updates=true`; if pending updates are present, reconcile them before cutover.
- Treat Telegram's webhook `secret_token` as a shared header credential over HTTPS. Telegram does not sign the body or provide a signed timestamp for each webhook; persistent `update_id` deduplication is the replay control. Rotate the secret immediately if exposed, and never log update bodies or the header.
- Generate a new high-entropy Telegram webhook `secret_token` locally, put it in the Worker with `wrangler secret put TELEGRAM_WEBHOOK_SECRET` through stdin, and call `setWebhook` with the exact deployed URL, allowed update list, and `drop_pending_updates=false`.
- Verify `getWebhookInfo`, then send one controlled development message and verify the corresponding D1 update, queued processing, bot acknowledgement, and audit/outbox state without logging user content or credentials.
- If cutover health fails, restore the saved webhook URL/settings (only when the prior token configuration is known), keep all pending updates, and restart the Python poller only after the webhook has been removed. Do not claim rollback if the prior secret is unknown.

The current bot's pre-change snapshot is stored locally outside Git at `work/chitoproject-runtime/telegram-webhook-before.json`; the observed URL was empty and pending count was zero. This snapshot does not substitute for a fresh pre-cutover query.

## Current candidate checks

```powershell
cd cloudflare/serverless-app
npm test
npm run check
npx.cmd wrangler deploy
curl.exe -i https://chito-project-serverless-dev.chi2play-official.workers.dev/health
```

The present health response is `scaffold_only`; the webhook returns `503 not_ready`. These checks verify only the disabled scaffold. They are not cutover authorization or proof of application readiness.
