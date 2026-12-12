# Serverless Migration Status

**Branch:** `codex/serverless-full-migration`

**Baseline:** `6e411b088beb2d892a288cbc4c32df7a0296634f`

**Status date:** 2026-12-12

The current checkpoint completes Phase 0 source audit and publishes a separately sourced cost/quota report. The migration is not production-ready. No application cutover, production account access or changes, or data movement occurred. One temporary, unclaimed Cloudflare preview account was used only for the Phase 1 development Worker.

## Phase checklist

| Phase | Status | Evidence / exit criteria |
|---|---|---|
| 0 — Complete source audit | **Complete** | [SERVERLESS_AUDIT.md](SERVERLESS_AUDIT.md) inventories system features, model/migration history, security controls, deployment shape, and risks. [SERVERLESS_COSTS.md](SERVERLESS_COSTS.md) lists current official quotas and costs. |
| 1 — Secure Telegram Serverless integration POC | **BLOCKED — secure integration not proven** | POC scaffold, Node unit tests, and a temporary development Worker exist. Actual Telegram runtime crypto and signed end-to-end request are not tested; Telegram KV confidentiality/access controls are not documented sufficiently for a secret vault; temporary Wrangler secret write is unauthenticated; local integrated Durable Object request returns 503. See [PHASE1_POC_REPORT.md](PHASE1_POC_REPORT.md), [TELEGRAM_RUNTIME_CAPABILITIES.md](TELEGRAM_RUNTIME_CAPABILITIES.md), [TELEGRAM_SECRET_PROVISIONING.md](TELEGRAM_SECRET_PROVISIONING.md), and [PHASE1_SECURITY_TESTS.md](PHASE1_SECURITY_TESTS.md). |
| 2 — Database and migration tools | Not started | Versioned D1 schema, export/import, file mover, verifier, machine-readable migration report, and recovery rehearsal. Requires Phase 1 choice and confidential local staging snapshot/representative fixture; no production data access. |
| 3 — Core backend | Not started | Worker API for all core entities, permissions, conversations, project transitions, payment stages, files, reports, and audits, with parity and race-condition tests. |
| 4 — Telegram bot | Not started | Full customer/team flow parity through Telegram Serverless and shared Worker API. |
| 5 — Bale bot | Not started | Webhook receiver, duplicate validation, messaging/file transfer, and shared business logic parity. |
| 6 — Admin panel | Not started | Complete Persian RTL panel on Pages with all current functions, security, and role checks. |
| 7 — Files, payment, archives | Not started | Private R2 migration; server-side ZarinPal; compatibility for existing links; AES ZIP proof, 7-Zip test, legacy archive read, and performance measurement. |
| 8 — Queue and scheduling | Not started | Durable D1 ledgers, ordering, retries/DLQ/recovery, broadcasts, cleanup, and two-day/one-day reminders. |
| 9 — Integration testing | Not started | Full local/staging tests, including migration fixtures and both providers; live production services remain out of scope. |
| 10 — Migration readiness | Not started | Backup/restore, production migration and rollback checklist, capacity/cost validation. Prepare only; do not cut over. |

## Verification run for this checkpoint

Run from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check app tests
node --test cloudflare/checkout/worker.test.mjs
```

Results on the unchanged Python/checkout application:

- `pytest`: **27 passed** (`2.41s`). Test fixture uses in-memory SQLite and a temporary upload path.
- Ruff: **All checks passed**.
- Node checkout Worker tests: **4 passed, 0 failed**.
- `alembic heads`: `0007_website_checkout (head)`.

The Python test environment required a repo-local ignored `.venv` and `tzdata` for this Windows host. The `tzdata` install was local-only; `pyproject.toml` was not changed. These tests do not validate new serverless code because none has been added in this Phase 0 checkpoint.

## Next executable task

Phase 1 remains the only active milestone. Do not start Phase 2. Clear the blockers in [PHASE1_POC_REPORT.md](PHASE1_POC_REPORT.md):

1. Link `poc/telegram-serverless` to the dedicated development bot and confirm `tgcloud status` reports it. The latest status in that folder still says “Not linked to a bot yet.” Keep the bot credential local.
2. Run `npx tgcloud run tasks/cryptoProbe '{}'` on Telegram Serverless and record the API booleans and RFC 4231 result.
3. Resolve the secret-store decision. Telegram KV is not approved as a confidential HMAC key vault on the evidence reviewed. Do not store a shared key there unless the confidentiality and access controls are established and accepted.
4. Configure the Worker key using an authorized secret-management path. The temporary preview account used here was unauthenticated for `wrangler secret put`; do not claim it without explicit authorization.
5. Fix the integrated local Durable Object path that returned 503, then verify first-use and duplicate replay behavior.
6. Only after these gates pass, run the signed development-bot update through SDK `fetch` and the complete positive and negative matrix against the isolated Worker. Update the architecture decision from new evidence; keep Phase 2 unstarted in this task.

No live BotFather webhook, production bot, Bale webhook, ZarinPal callback, Cloudflare production Worker, production database, or production object store was changed.

## Phase 1 POC verification

- Worker unit tests: 25 passed using Node.js and an in-memory replay-store adapter.
- Provisioning unit tests: 5 passed with mock KV.
- Node Web Crypto probe and RFC 4231 HMAC-SHA256 case 1: passed on Node.js 24.19.0 only.
- Cloudflare Wrangler: 4.173.1; isolated temporary Worker deployment succeeded at <https://chitoproject-phase1-telegram-auth-poc.smart-amaryllis.workers.dev>. No account claim was made and no Worker key was configured.
- Remote method/path/missing-signature checks rejected as expected (405/404/401).
- Local integrated Wrangler signed request failed with 503 from the Durable Object replay path.
- Telegram Serverless: <code>npm run status</code> reports “Not linked to a bot yet” in <code>poc/telegram-serverless</code>; the actual runtime task and real update flow were not run.

Option **B** is the current architecture decision: a secure path may be possible with additional verified runtime and secret-store configuration, but this POC does not prove it. Phase 1 remains **BLOCKED** under the hard security requirement. Do not begin Phase 2 until the blockers in [PHASE1_POC_REPORT.md](PHASE1_POC_REPORT.md) are cleared.
