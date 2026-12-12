# ChitoProject Serverless Migration Audit

**Audit date:** 2026-12-12

**Audited baseline:** `main` at `638123b90bcbec92b53204247a801c48dc46b32c`

**Working branch:** `codex/serverless-full-migration`

**Scope:** source, models, Alembic history, tests, deployment files, current Cloudflare checkout Worker, and current official platform documentation. No production service or production data was accessed.

## Executive summary

ChitoProject is a mature Python 3.12 application, not just a bot. FastAPI, SQLAlchemy async, PostgreSQL, Alembic, Jinja templates, Telegram and Bale adapters, an admin site, payment stages, encrypted delivery archives, persistent update/outbox processing, and local file storage share one business model. The checked-in Cloudflare checkout Worker currently proxies to the VPS; it is not an independent backend.

The requested target can be mapped to Telegram Serverless, a Cloudflare Worker API, D1, R2, Queues, Cron, Workflows, and Pages. It cannot safely be produced by mechanically translating Python handlers or ORM tables. D1 has different transaction semantics, Workers impose short CPU budgets on Free, the Telegram runtime documents no HMAC/crypto API, and archive compatibility requires an interoperable AES ZIP implementation. Phase 0 is complete; Phase 1 must first demonstrate the signed Telegram-to-Worker request with an isolated development bot.

**Migration readiness: not ready.** No serverless application code has been cut over, no D1/R2 copy exists, and no integration with development or production accounts was performed.

## Scope and evidence

- Audited the tracked repository at the stated baseline: 110 tracked files, 45 Python files, five Python test modules, and seven Alembic revisions; Alembic head is `0007_website_checkout`.
- Inspected all SQLAlchemy model and Alembic definitions, core bot/payment/checkout/admin/file-processing modules, deployment configuration, current Cloudflare Worker, tests, and existing project documentation.
- Ran the existing Python tests and lint, plus the current checkout Worker tests. Results are in [SERVERLESS_MIGRATION_STATUS.md](SERVERLESS_MIGRATION_STATUS.md).
- Checked current official Telegram and Cloudflare documentation on 2026-12-12. The cost figures and limits are separated into [SERVERLESS_COSTS.md](SERVERLESS_COSTS.md).
- Did not access a production `.env`, database, uploaded files, Telegram/Bale tokens, ZarinPal account, or Cloudflare account. The repository has no production database export or file inventory.

## Current system inventory

### Runtime and deployment

| Area | Current implementation | Migration implication |
|---|---|---|
| HTTP/admin/checkout | FastAPI, Jinja2, HTML/CSS/JavaScript | Rebuild UI as static Pages assets and implement authenticated Worker APIs; preserve route permissions and Persian RTL behavior. |
| Database | Async SQLAlchemy and PostgreSQL in production; SQLite is used by tests | Convert each query and lock-sensitive transition to explicit D1 SQL and concurrency-safe state changes. |
| Telegram | Python long-polling adapter and shared application services | Telegram Serverless handlers need a thin adapter around the shared Worker API; its runtime has no Python, filesystem, or npm package support. |
| Bale | Independent Python long-polling adapter over Bale's Bot API | Replace polling with a Worker webhook while retaining platform-specific send, callback, and file behavior. |
| Background processing | systemd API, Telegram poller, Bale poller, and worker services; durable inbox/outbox in SQL | Replace with signed webhooks, D1 inbox/outbox, Queues, Cron, and carefully scoped Workflows. |
| Files | Local random storage keys, metadata/checksum validation, local upload root | Move bytes to private R2; keep authorization and file metadata in D1; migrate files with hashes and a manifest. |
| Checkout | Python ZarinPal flow plus Cloudflare reverse proxy | Implement payment creation and server-to-server verification in a Worker; preserve old signed order links and callback semantics. |

The exact set of systemd units and production environment settings varies by host and was not verified against a live server. Repository deployment files document the intended setup.

### Customer Telegram flow

- Accept private chats, `/start`, registration, and project tracking.
- Registration: select the active computer discipline, title, description, up to five files, deadline note, budget, optional extras (documents/slides/video), review, edit, and confirm.
- Show FAQ/support paths and project status; keep the chat compact with edited control messages and inline actions.
- File input is checked against configured upload size, allowed type/extension, and SHA-256 metadata. Callback payloads must remain within Telegram's 64-byte limit.

### Team bot and project workflow

- Link staff accounts through expiring bot-link challenges; serve role-scoped assigned work, review queues, team conversations, project status/assignment/deadlines, delivery upload/review, and reports.
- Existing project transitions are enforced in backend logic: `submitted` → `reviewing`, `needs_info`, `declined`, or `canceled`; `reviewing` → `needs_info`, `in_progress`, `declined`, or `canceled`; `needs_info` → `submitted`, `reviewing`, or `canceled`; `in_progress` → `completed` or `canceled`. Terminal states are not reopened through ordinary transitions. Payment-stage rules further constrain completion.
- Deadline reminders are sent two days and one day before the deadline. User-facing dates use Asia/Tehran; server scheduling should use UTC.
- Outgoing messages are persisted and ordered per chat with bounded concurrency. Incoming updates are persisted before advancing poll offsets, deduplicated, claimed with database locks, retried up to 12 times with backoff, and processed idempotently where business operations permit.

### Roles and permission sets

The five current roles and their backend permission keys are:

| Role | Current permissions |
|---|---|
| Owner | `*` |
| Manager | `projects.read`, `projects.manage`, `projects.review`, `team.invite`, `site.manage`, `reports.read`, `messages.reply`, `customers.read` |
| Reviewer | `projects.read`, `projects.review`, `messages.reply` |
| Contributor | `projects.assigned.read`, `projects.execute`, `messages.reply` |
| Support | `messages.reply`, `customers.read` |

Page visibility alone is not authorization. The Worker API must enforce these permissions for every operation and file download.

### Conversation archive

- Persist incoming, outgoing, edited, and system/event messages with revisions and metadata; associate uploaded files by opaque storage keys.
- Preserve support-session boundaries, hidden/read state, search and unread behavior, customer/staff sender identity, platform, and project linkage.
- “Clear chat” currently deletes messages from the remote messenger for the active support session but retains the local transcript. Owner transcript deletion is a separate operation with an audit event. These actions must remain distinct.
- Raw incoming provider updates are cleared after processing. Durable update dedupe and retry state must remain in the canonical database rather than relying solely on a short-retention queue.
- Delivery to Telegram/Bale cannot be guaranteed exactly once if the provider accepts a message but the acknowledgement is lost. Preserve dedupe keys, record delivery status, and make retries visible and safe.

### Admin panel and reports

The current Persian RTL, server-rendered admin panel includes dashboard, projects and project detail, conversations and transcripts, team/invites, statistics, audit log, site content, profile, login/owner activation/team joining, broadcasts, payment-stage/checkout controls, private file downloads, search/filter/pagination, unread state, and role-based controls. Reports include Shamsi calendar handling and charts. Rebuild must preserve the page set, flows, permission gates, and accessible Persian layout.

### Payments and delivery archives

- ZarinPal online staged payments are available to Telegram/Bale; manual card receipt is supported for Bale when configured.
- A payment stage tracks version, status, amount, gateway authority/reference, expiry, receipt, preview/archive keys, and delivery state. Default payment window is six hours, with at most two revisions per stage.
- The Python application creates WinZip AES-256 encrypted ZIP files with `pyzipper`; password material is HMAC-SHA256-derived from `PAYMENT_ARCHIVE_KEY` and stage identity/version. The archive size cap is 45,000,000 bytes.
- Website order links use signatures derived from `SECRET_KEY` and carry stage id, version, expiry, and signature. Valid existing links must continue to verify during the migration.
- Required before replacing archive generation: prove WinZip AES-256 interoperability in JavaScript, open a generated archive with 7-Zip, read an existing Python-generated archive, verify password derivation, and benchmark CPU/memory against the selected Worker plan. This has not been done.

## Database inventory and migration risks

The SQLAlchemy model inventory contains 24 canonical tables:

`customers`, `admin_users`, `platform_identities`, `conversations`, `conversation_hidden`, `conversation_read`, `broadcasts`, `conversation_messages`, `projects`, `project_deliveries`, `project_delivery_files`, `payment_stages`, `project_events`, `conversation_files`, `attachments`, `admin_invites`, `owner_activation`, `bot_link_challenges`, `admin_sessions`, `login_throttles`, `incoming_updates`, `poller_leases`, `outbox_messages`, and `audit_events`.

The seven Alembic revisions run through `0007_website_checkout`. Models/migrations include foreign keys, uniqueness constraints, indexes, JSON metadata, timestamps, integer amounts, and platform-specific identifiers. The audit found code paths using `SELECT ... FOR UPDATE`, row claims, and multi-step state transitions.

### Required D1 design work

- Reconcile each actual Alembic revision with current SQLAlchemy models; build versioned D1 migrations and schema validation before import.
- D1 rejects `BEGIN`, `COMMIT`, `ROLLBACK`, and savepoint control through Worker bindings. Use `DB.batch()` only for a known fixed write set. For conditional transitions and work claims, use guarded `UPDATE ... WHERE ... RETURNING` and prove race behavior. D1 batches cannot branch on an earlier read result.
- Replace `FOR UPDATE SKIP LOCKED` semantics deliberately. Preserve atomic inbox/outbox claims, per-chat ordering, idempotency, and payment-stage concurrency; do not make a read-then-write translation.
- Keep integer monetary values, stable identifiers, timestamps, JSON content, password hashes, revisions, gateway references, and relationships. Validate D1 column, row-size, statement, query-count, and per-invocation limits.
- A D1 database is limited to 500 MB on Free and 10 GB on Paid. Production DB size and query volume are unknown, so free-tier fit is not established.

### Required migration deliverables (not yet implemented)

1. PostgreSQL export to versioned JSONL or equivalent without exposing credentials.
2. D1 schema migration system and import tool.
3. R2 file copier and manifest with source/destination SHA-256 checks.
4. Verification report: per-table counts, primary-key uniqueness, foreign keys, indexes, representative records, payment references, archive accessibility, and file checksums.
5. Rehearsed rollback/recovery procedure that does not mutate production automatically.

There is no production DB snapshot or uploaded-file inventory in this workspace; no source counts, D1 capacity estimate, or migration verification can be reported yet.

## Security audit findings

### Existing controls to preserve

- Argon2id password hashing (configured at time cost 3, 64 MiB memory, parallelism 2), digest-only opaque session tokens, CSRF protection, secure production cookies, login throttling, expiring one-use owner activation and staff invites, bot-link challenges, and audit events.
- Production configuration requires HTTPS and PostgreSQL. Uploaded files use opaque random keys and private application routes rather than public paths.
- Payment status must be based on server-to-server ZarinPal verification, including amount/reference checks and duplicate callback handling, never the browser success page.
- Keep `SECRET_KEY`, `PAYMENT_ARCHIVE_KEY`, Telegram/Bale credentials, and ZarinPal merchant credentials out of Git, logs, tests, and customer-facing responses. Do not copy secrets into Cloudflare environment variables that are exposed to browser code.

### Blocking integration issue: Telegram request signing

The target protocol requires timestamp, nonce, update ID, method, path, body digest, and HMAC-SHA256 signature. Current Telegram Serverless docs describe project modules, SDK outbound `fetch`, a platform token for CLI access, and built-in storage. The docs do **not** document a crypto/HMAC API or a runtime secret store for project modules. They also state that runtime modules can see only the SDK and project modules, with no npm packages or filesystem.

Therefore a private `tgcloud/lib/private_config.js` module is not by itself secure provisioning: a secret embedded in a deployed project module becomes deployed code. This audit did not receive an isolated BotFather development bot/CLI access token and cannot test candidate runtime primitives. **Do not implement or claim a signed integration until the official runtime exposes a documented secure key source and HMAC implementation that passes a real development-bot to local/staging Worker round trip.** If the platform cannot supply that, use another authorized server-side integration route; do not downgrade to a static shared header or place the secret in source.

Worker-side validation should use constant-time signature comparison where supported, timestamp window checks, nonce replay storage with bounded retention, update-ID dedupe, exact method/path/body hashing, strict content type/body size, and generic failure responses. Secrets should enter the Worker with Wrangler secret provisioning, not `vars` or checked-in files.

### Other security gates

- Bale webhook docs only list the webhook URL; no provider secret-header feature was documented. Use a high-entropy unguessable path, validate request shape/body size, deduplicate provider update ids, and avoid logging the path. Confirm current Bale webhook behavior against the actual development bot before enabling it.
- Every Worker route needs explicit authentication, role checks, CSRF/origin policy for browser sessions, request limits, and audit logging for sensitive actions.
- R2 buckets must remain private. Serve objects only after backend authorization or short-lived signed access. Preserve MIME validation, extension allowlist, random keys, filename sanitization, size cap, and SHA-256 verification.
- Maintain backup/restore drills for D1 and R2, secret rotation procedures, and incident-safe recovery for queues, retries, and callback replay.

## Target service mapping

| Existing responsibility | Proposed target | Required proof before it is relied on |
|---|---|---|
| Telegram poller and Python bot adapter | Telegram Serverless handlers → authenticated Worker API | Runtime HMAC support, safe secret provisioning, real dev-bot round trip, update dedupe. |
| Shared Python business logic | Cloudflare Worker modules | Complete route/permission coverage and parity tests; no Python runtime assumed. |
| PostgreSQL/SQLAlchemy | D1 | D1 schema/import, lock replacement, atomic payment/update transitions, capacity/query assessment. |
| Local uploaded files | Private R2 | Authenticated upload/download, migration manifest, checksum parity, archive policy. |
| Pollers/systemd worker/outbox | Bale webhook + D1 ledger + Queues | Replay-safe webhook, per-chat serialization, backoff/DLQ, durable recovery beyond queue retention. |
| Reminders and cleanup | Cron; Workflow only for durable multi-step work | UTC schedules; preserve 2-day/1-day reminders and Asia/Tehran display; test missed/overlapping runs. |
| Jinja2 admin site | Pages static frontend + Worker APIs | Recreate every current admin function and permission gate; keep API off the public site origin or secure it correctly. |
| Checkout reverse proxy | Independent Worker checkout with D1/R2 | Existing-link compatibility, server-side payment verification, duplicate/expired/amount-mismatch cases, archive compatibility. |
| Bale poller | Bale Worker webhook | Webhook validation and supported Bale message/file/callback semantics. |

Cloudflare static Pages assets can be served without invoking Functions; Pages Functions consume Worker request/CPU quotas. Telegram Serverless endpoints are for authenticated Telegram Mini Apps and are not a general application API, so the shared backend still belongs on Cloudflare Workers.

## Test evidence and limitations

See [SERVERLESS_MIGRATION_STATUS.md](SERVERLESS_MIGRATION_STATUS.md) for exact commands and results. The legacy Python suite and lint pass locally, and existing checkout Worker unit tests pass under Node. Those results verify the current implementation only. They do not prove D1 behavior, R2 privacy, Telegram Serverless authentication, Bale webhooks, ZarinPal live callbacks, imported production data, 7-Zip archive compatibility, or deployment behavior.

## Production migration decision

**Do not cut over.** The current Python application remains the only complete implementation. The next executable step is Phase 1 in [SERVERLESS_MIGRATION_STATUS.md](SERVERLESS_MIGRATION_STATUS.md): with an isolated development Telegram Serverless bot and a non-production Cloudflare account, verify whether the Telegram runtime can securely produce the required HMAC, then run one signed update through a local/staging Worker. Only after that succeeds should the Worker/D1/R2/Queue scaffold be selected and tested. If the documented runtime cannot safely sign, stop and decide an alternative server-side ingress before migrating business logic.
