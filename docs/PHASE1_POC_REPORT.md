# Phase 1 — Secure Telegram Serverless Integration POC

**Date:** 2026-12-12
**Branch:** <code>codex/serverless-full-migration</code>
**Checkpoint before Phase 1 work:** <code>6e411b088beb2d892a288cbc4c32df7a0296634f</code>

## Decision

**Architecture choice: B — secure communication is plausible only with additional verified configuration; the Phase 1 integration remains BLOCKED.**

Option A is not supported by evidence. The actual Telegram Serverless crypto probe and signed Telegram-to-Worker request were not run. Telegram KV’s reviewed documentation does not establish secret-vault confidentiality or module-level access controls, and the temporary Cloudflare preview workflow did not provide an authenticated Worker secret-write path in this run. The integrated local Worker also returned 503 from its Durable Object replay path.

Do not start Phase 2 until the blocking items below are resolved and actual end-to-end evidence is recorded.

## Scope and safety

- Only Phase 1 POC files and Phase 1 reports were added.
- No business functionality was migrated.
- No production bot, production account, service, database, bucket, or queue was changed. One temporary, unclaimed Cloudflare preview account was used only to deploy the isolated development Worker.
- The Cloudflare Worker is a separate development-only preview deployment with only a SQLite Durable Object replay store. It has no production bindings and no HMAC key.
- No Telegram project secret or Cloudflare temporary credential/claim URL was committed, logged, or disclosed.
- No temporary Cloudflare account was claimed.
- Phase 2 and main-branch merge were not started.

## What was implemented

### Isolated Telegram Serverless project

<code>poc/telegram-serverless</code> contains:

- A task probe for <code>globalThis.crypto</code>, <code>crypto.subtle</code>, <code>importKey</code>, <code>sign</code>, <code>getRandomValues</code>, <code>TextEncoder</code>, and RFC 4231 HMAC-SHA256 test case 1.
- A development-only message handler that forwards only a numeric update ID and fixed marker; it does not forward message text, chat ID, or other user content.
- A Mini App initial-provisioning endpoint that requires <code>ctx.initData.user.id</code>, checks an explicit owner ID, uses atomic KV compare-and-swap, returns only the key ID, and never logs or returns the key.
- A minimal Mini App form with restrictive content-security policy and no third-party scripts.

The configured owner ID remains the unusable placeholder <code>0</code>. The Worker URL is also an invalid placeholder in source. No key was placed in tracked code.

### Cloudflare Worker protocol

<code>cloudflare/telegram-auth-poc</code> implements a canonical HMAC-SHA256 request over:

1. protocol version,
2. key ID,
3. timestamp,
4. cryptographically random nonce,
5. update ID,
6. HTTP method,
7. exact path,
8. exact content type,
9. SHA-256 body digest.

The Worker checks method and exact path, rejects query strings, requires JSON content type, caps request bodies at 64 KiB, checks timestamp age (300 seconds) and future skew (60 seconds), verifies the body digest and HMAC with Web Crypto, checks the body update ID against the signed header, and returns a minimal acknowledgment. It uses <code>crypto.subtle.verify</code> for signature verification. Key IDs support current and previous keys for rotation.

Replay claims use a SQLite-backed Durable Object with a unique nonce, unique update ID, and 15-minute claim lifetime. Cloudflare documents SQLite Durable Object transactions as atomic. The standalone local Durable Object probe accepted a first claim and rejected the same claim again. However, the integrated local Worker request failed with 503 at the Durable Object call and must be fixed and re-tested before this replay control is considered proven in the POC.

## Findings

### Runtime cryptography

The isolated probe code is ready. A local Node.js 24.19.0 check returned true for all listed APIs and passed RFC 4231 case 1. This is only a development-host result. The Telegram Serverless docs do not document Web Crypto availability, and the actual Telegram task was not executed.

The isolated project's <code>npm run status</code> output said <strong>Not linked to a bot yet</strong>. As a result, <code>npx tgcloud run tasks/cryptoProbe '{}'</code> was not run. No statement about Telegram runtime cryptography is made.

### Secret provisioning

Local unit tests pass for owner checks, one-time CAS, malformed material, and returning only a key ID. The actual endpoint was not exercised with Telegram-verified init data. A fabricated <code>--ctx</code> is not acceptable because the CLI context is caller-supplied, not platform-verified.

Telegram documents persistent KV and atomic operations, but the reviewed documentation does not establish at-rest confidentiality, a secret-manager guarantee, or per-module access controls. Every project module can access the SDK KV surface. This evidence is not sufficient for the required confidential HMAC key store, so Telegram KV provisioning is **BLOCKED** pending an approved secret store or a revised architecture.

### Temporary Cloudflare preview

Installed Wrangler was 4.173.1, above Cloudflare’s minimum 4.102.0 for temporary deployments. The Worker was deployed and redeployed using the temporary workflow. It is reachable at:

<https://chitoproject-phase1-telegram-auth-poc.smart-amaryllis.workers.dev>

The temporary account was not claimed. A secret-write attempt failed because the isolated Wrangler context was unauthenticated; no HMAC key is configured. The Worker therefore fails closed on signed requests. The temporary deployment and remote reject-path checks do not prove successful HMAC verification.

### Test results

- Worker Node unit suite: 25 passed.
- Telegram provisioning mock unit suite: 5 passed.
- Node crypto probe, including RFC 4231 case 1: passed.
- Local integrated Wrangler signed request: failed with 503 from the replay-store path.
- Remote temporary Worker: GET returned 405, missing-signature POST returned 401, query path returned 404, and PUT returned 405.
- Actual Telegram crypto task, real update, actual verified Mini App provisioning, remote correct-signature acceptance, and the complete remote negative matrix: not run.

Full results and commands are in [PHASE1_SECURITY_TESTS.md](PHASE1_SECURITY_TESTS.md). Runtime review is in [TELEGRAM_RUNTIME_CAPABILITIES.md](TELEGRAM_RUNTIME_CAPABILITIES.md). KV analysis and provisioning decision are in [TELEGRAM_SECRET_PROVISIONING.md](TELEGRAM_SECRET_PROVISIONING.md).

## Blockers to clear

1. Link the exact isolated POC folder to the dedicated development bot and confirm <code>tgcloud status</code> reports that bot, without sharing credentials.
2. Run the crypto probe on Telegram Serverless and preserve its booleans/test-vector result without keys.
3. Obtain and document an acceptable confidential server-side secret store. KV alone is not approved by the evidence reviewed here.
4. Configure the Worker secret through an authorized mechanism without putting key material in source, Wrangler variables, logs, or chat. Do not claim the temporary Cloudflare account without explicit authorization.
5. Fix the integrated local Worker Durable Object call and rerun replay checks.
6. Run a real non-production update through SDK fetch, record only a test ID/result, then execute the complete negative matrix against the remote Worker.

## Official references

- [Telegram Serverless](https://core.telegram.org/bots/serverless/)
- [Cloudflare temporary preview accounts](https://developers.cloudflare.com/workers/platform/claim-deployments/)
- [Cloudflare Workers Web Crypto](https://developers.cloudflare.com/workers/runtime-apis/web-crypto/)
- [SQLite-backed Durable Object storage](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/)
- [Durable Object namespace API](https://developers.cloudflare.com/durable-objects/api/namespace/)
