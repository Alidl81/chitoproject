# Serverless Migration Status

**Branch:** `codex/serverless-full-migration`

**Baseline:** `638123b90bcbec92b53204247a801c48dc46b32c`

**Status date:** 2026-12-12

The current checkpoint completes Phase 0 source audit and publishes a separately sourced cost/quota report. The migration is not production-ready. No application cutover, production access, account changes, or data movement occurred.

## Phase checklist

| Phase | Status | Evidence / exit criteria |
|---|---|---|
| 0 — Complete source audit | **Complete** | [SERVERLESS_AUDIT.md](SERVERLESS_AUDIT.md) inventories system features, model/migration history, security controls, deployment shape, and risks. [SERVERLESS_COSTS.md](SERVERLESS_COSTS.md) lists current official quotas and costs. |
| 1 — Architecture and proof of concept | **Blocked at the first integration gate** | Need isolated Telegram Serverless dev bot and account access to test a documented secure key source + HMAC implementation through a signed request to local/staging Worker. Official runtime docs do not document crypto/HMAC or a user secret store. No integration is claimed. |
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

1. Create a separate development bot with Telegram Serverless enabled in BotFather and obtain its CLI access token locally. Do not send tokens in chat or commit them.
2. In an isolated, non-production Cloudflare account, create a local/staging Worker project. Store the Worker-side HMAC key with Wrangler secret management.
3. Verify from the actual Telegram Serverless runtime whether a documented HMAC/Web Crypto primitive and secure secret provisioning mechanism exist. Run a nonce/timestamp/body-digest signed request to a local/staging Worker and test invalid signature, expiry, duplicate nonce, duplicate update ID, and body tampering.
4. If that path works, commit the Phase 1 scaffold and tests, then proceed to D1 schema/transaction POC and R2/Queue bindings. If not, stop the Telegram integration milestone and select an authorized server-side ingress design before porting application features.

No live BotFather webhook, production bot, Bale webhook, ZarinPal callback, Cloudflare production Worker, production database, or production object store was changed.
