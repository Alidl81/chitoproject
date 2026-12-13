# ChitoProject Serverless Migration Status

- **Branch:** `codex/serverless-full-migration`
- **Starting checkpoint:** `6e411b088beb2d892a288cbc4c32df7a0296634f`
- **Status:** **NOT LIVE — launch blocked**
- **Status date:** 2026-12-13 (Asia/Tehran)

The final execution context superseded the earlier Phase 1-only setup. Work now targets a separate Cloudflare Worker using Telegram Bot API webhooks and Telegram's `secret_token` header. The earlier Telegram Serverless HMAC POC remains historical evidence and does not establish a deployed application integration. No production service or webhook was changed, and no Phase 2 business migration is being reported as complete.

## Current decision

**Option B for the launch candidate:** Telegram-to-Worker authentication can use Telegram Bot API's documented webhook `secret_token`, persistent D1 update-ID deduplication, and a Cloudflare Queue. The isolated candidate Worker is deployed with its application disabled, and no real Telegram update has been sent through it. This is a supported protocol design, not end-to-end proof or a live application. The Bot API webhook secret is a shared header value over HTTPS; it does not cryptographically sign the body or provide a signed timestamp. Replay protection here is persistent update-ID deduplication, not the timestamp/nonce HMAC protocol from the earlier POC. See [Telegram setWebhook](https://core.telegram.org/bots/api#setwebhook).

**The launch is blocked.** Do not call the project live or cut over the main bot until the gates below are complete. Telegram Serverless-to-Worker HMAC was not proven in the actual Telegram runtime; this direct Bot API webhook design does not rely on that runtime.

## Current Cloudflare resources

Cloudflare authentication was verified with `npx.cmd wrangler whoami`. The logged-in account reported no paid account subscriptions. Wrangler is `4.173.1`.

| Resource | Current state | Details |
|---|---|---|
| Candidate Worker | Deployed, disabled | `https://chito-project-serverless-dev.chi2play-official.workers.dev`; version `a8f3523d-9832-4629-9bce-06035d2289c0`; `APP_MODE=disabled`. It is separate from the existing checkout proxy. |
| D1 | Created and schema-applied | `chito-project-serverless-dev`, ID `9a86f7ee-2805-4925-a7ed-e24d3cbc0aa1`, region `EEUR`. It contains the 24 source-model tables and 36 indexes plus Cloudflare migration metadata. No source rows were copied. |
| Queue | Created and bound | `chito-project-incoming-dev`; producer and retry/DLQ consumer are configured. The consumer parks unprocessed updates; Python business handlers have not been ported. |
| Dead-letter Queue | Created | `chito-project-incoming-dlq-dev`. |
| R2 | **Unavailable / blocked** | `wrangler r2 bucket list` returned Cloudflare error `10042` asking to enable R2 through the dashboard. [Official R2 onboarding](https://developers.cloudflare.com/r2/get-started/) requires a subscription checkout; [free allowances](https://developers.cloudflare.com/r2/pricing/) do not prevent billable overage. No R2 activation or bucket creation was attempted. |
| Secrets | None set on candidate | The main bot token and payment details are not in source. Owner/payment secret provisioning is available locally but was not run because the owner ID/card details are not in the project context. |

The D1 schema was generated from `app.models.Base.metadata`. It is an empty development schema, not a database migration. It must not be used to replace historical data.

## Telegram and historical data state

- The Desktop token was read locally with the owner's explicit authorization and verified through a temporary, deleted preflight Worker. `getMe` identified `ChitoProject_bot` (`8610437853`). The token was not printed, added to source, or found in a text-file scan of the repo and relevant Wrangler/npm logs.
- The latest `getWebhookInfo` result for the main bot had an empty webhook URL, `pending_update_count: 0`, and allowed updates `message`, `edited_message`, and `callback_query`. No `setWebhook` call was made and no pending updates were discarded. A sanitized local pre-change snapshot is outside Git at `work/chitoproject-runtime/telegram-webhook-before.json`.
- The checked-in `deploy/systemd/chitoproject-telegram.service` runs the existing Python long-polling bot. The Python application remains the source of truth and still depends on the VPS for current functionality.
- No original application database or uploaded files are present in this checkout; `data/uploads` contains only `.gitkeep`. The deployment guide references `/var/lib/chitoproject` on the VPS, but no VPS database was accessed. **Historical data migration has not succeeded and has not been attempted.**
- No owner Telegram ID was found in the tracked configuration or available local database. No card number or account-holder name was available in the Codex context.

## Implemented candidate code

`cloudflare/serverless-app` contains an isolated Worker, D1 schema migration, webhook ingress, and queue retry/DLQ wiring. The webhook requires `APP_MODE=enabled`, D1, Queue, a configured Telegram webhook secret, JSON content type, a body no larger than 1 MiB, and a valid integer `update_id`. It uses Web Crypto HMAC `verify` to compare the shared header token, inserts updates under the source database's unique `(platform, update_id)` constraint, and returns success only after durable handoff. Retry after an uncertain Queue response can re-enqueue the existing pending row; processing is not yet implemented. Pending queue messages retry and move to the configured DLQ rather than being acknowledged as handled.

The Worker currently implements only a non-secret health response and fail-closed webhook/inbox scaffolding. Customer registration, project submission, conversations, project tracking, team management, payment receipts, administrator review, file delivery, admin Pages, and historical data import are **not implemented** in the Worker. Manual payment mode is selected in dev vars (`PAYMENT_MODE=manual_card`, `ZARINPAL_ENABLED=false`), but no payment UI or review flow is live. Existing ZarinPal code and records were not changed.

`cloudflare/serverless-app/scripts/provision-owner-payment-secrets.ps1` collects the owner ID and manual card/account-holder details locally. Card and holder inputs use non-echoing secure prompts; values go to Wrangler stdin and only Worker Secrets are written. It has not been run. No secret values were committed or deployed.

## Verification performed

From the repository root:

```powershell
.\.venv\Scripts\python.exe cloudflare/serverless-app/scripts/generate_schema.py
.\.venv\Scripts\python.exe cloudflare/serverless-app/scripts/verify_schema.py
```

Result: **24 tables, 36 indexes, 0 foreign-key violations** in the in-memory SQLite verification.

From `cloudflare/serverless-app`:

```powershell
npm test
npm run check
npx.cmd wrangler --version
npx.cmd wrangler d1 migrations apply chito-project-serverless-dev --remote
npx.cmd wrangler d1 execute chito-project-serverless-dev --remote --command "SELECT count(*) AS table_count FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
npx.cmd wrangler d1 execute chito-project-serverless-dev --remote --command "SELECT count(*) AS index_count FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
npx.cmd wrangler d1 execute chito-project-serverless-dev --remote --command "PRAGMA foreign_key_check"
npx.cmd wrangler deploy
curl.exe -i https://chito-project-serverless-dev.chi2play-official.workers.dev/health
curl.exe -i -X POST -H 'content-type: application/json' --data-binary '{}' https://chito-project-serverless-dev.chi2play-official.workers.dev/api/telegram/webhook
npx.cmd wrangler queues list
```

Results: **10 candidate Worker Node tests passed**, syntax checks passed, remote D1 reported 26 tables including Cloudflare metadata, 36 indexes, and an empty foreign-key check. Deploy succeeded. Health returned `200` with `state=scaffold_only`; unauthenticated webhook call returned `503 not_ready`. Queue listing reported one producer and one consumer; no real queue message was sent. A first deploy attempt used a future compatibility date and was rejected; the config was corrected to `2026-12-12` (Cloudflare API UTC date), and the subsequent deploy succeeded.

The secret provisioning PowerShell file was syntax-parsed without running it. The pre-existing Python and checkout tests were previously recorded as passing in the Phase 0 report; they were not rerun in this launch turn. No actual Telegram runtime update, payment, file, admin workflow, or production request was tested.

## Hard launch gates

| Gate | State |
|---|---|
| Worker deployed | **Scaffold only; not application-ready** |
| D1 operational | **Development schema only; no business handlers or source rows** |
| Private R2 operational | **Blocked by account activation/checkout and overage risk** |
| Queue business processing | **Not implemented; pending messages retry to DLQ** |
| Main Telegram webhook correctly configured | **No; webhook remains empty** |
| Real Telegram update processed | **No** |
| Customer workflows | **Not ported** |
| Manual receipt submission and administrator decision | **Not ported** |
| File delivery | **Not ported; requires private object storage** |
| No VPS dependency | **No; current Python system remains active source of truth** |
| Historical migration | **Not attempted; source DB/files unavailable locally** |

Do not cut over. See [SERVERLESS_CUTOVER_RUNBOOK.md](SERVERLESS_CUTOVER_RUNBOOK.md) for gates and rollback constraints. The account-level R2 activation decision and local owner/payment inputs remain with the owner. Never move or overwrite the original database or uploaded files.

## Related audit and historical Phase 1 reports

- [SERVERLESS_AUDIT.md](SERVERLESS_AUDIT.md) — source system inventory and risks.
- [SERVERLESS_COSTS.md](SERVERLESS_COSTS.md) — Cloudflare plan limits and cost sources.
- [PHASE1_POC_REPORT.md](PHASE1_POC_REPORT.md), [TELEGRAM_RUNTIME_CAPABILITIES.md](TELEGRAM_RUNTIME_CAPABILITIES.md), [TELEGRAM_SECRET_PROVISIONING.md](TELEGRAM_SECRET_PROVISIONING.md), and [PHASE1_SECURITY_TESTS.md](PHASE1_SECURITY_TESTS.md) — historical Telegram Serverless HMAC POC; they do not prove this launch candidate.
