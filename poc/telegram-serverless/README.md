# Telegram Serverless Phase 1 POC

This is an isolated development project. It is not imported by the Python app and contains no production behavior. Do not log in with or deploy to the production bot.

## Local checks

```powershell
npm test
npx tgcloud status
```

The unit tests use Node's Web Crypto and a mock KV implementation. They do **not** prove the Telegram-hosted runtime or platform verification of `ctx.initData`.

## Actual Telegram runtime probe

After linking this project to a dedicated development bot only:

```powershell
npx tgcloud login
npx tgcloud run tasks/cryptoProbe '{}'
```

The probe prints only capability booleans and the pass/fail result for RFC 4231 HMAC-SHA256 test case 1. It never prints key bytes or random output. `tgcloud run` executes on the selected bot's real platform context; do not use a production bot.

The handler requires a real incoming message to the development bot and forwards only `{ update_id, phase1_poc: true }` to the configured Worker URL. It does not forward message text, chat ID, or other user content.

## Provisioning flow

Set the public `OWNER_TG_ID` and non-production `POC_WORKER_URL` in `tgcloud/lib/pocConfig.js`. The owner-only Mini App endpoint depends on platform-verified `ctx.initData`; do not test it using a fabricated `--ctx` value. The endpoint accepts a 32–64 byte hex HMAC key once, stores it in Telegram KV with atomic compare-and-swap, returns only the key ID, and never logs the key. `OWNER_TG_ID` is public configuration, not a credential.

The form temporarily holds the key in browser memory because the owner enters it; it clears the input on submit and the server never returns the key. Use a clean development Telegram client and do not load browser extensions or third-party scripts into the Mini App during provisioning. The raw key is stored in this isolated bot's KV, which is not yet approved as a production secret store; see [the provisioning analysis](../../docs/TELEGRAM_SECRET_PROVISIONING.md).

## Development-only Worker

The separate Worker under `cloudflare/telegram-auth-poc` uses a SQLite-backed Durable Object replay guard and supports current/previous HMAC key IDs during rotation. Start and test it locally:

```powershell
cd cloudflare/telegram-auth-poc
npm install
npm test
npm run poc:prepare-local
npm run dev
```

In a second terminal, run `npm run poc:test-local`. The script reads only the ignored `.dev.vars` key and prints request outcomes, not key material or request content. Remove `.dev.vars` after the test.

For the isolated remote POC, Wrangler 4.102.0 or later is required. Use only the temporary preview workflow, with the isolated Wrangler config directory and the output-filtering wrapper described in [the Phase 1 report](../../docs/PHASE1_POC_REPORT.md). The temporary account expires unless claimed; no claim was made. Do not bind production databases, buckets, queues, or secrets. Never place key material in tracked files, logs, or chat.
