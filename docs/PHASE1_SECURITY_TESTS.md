# Phase 1 Security Test Results

**Run date:** 2026-12-12
**Scope:** Isolated Telegram Serverless POC and development-only Cloudflare Worker. No production service or data was changed.

## Automated POC tests

Commands were run from each project directory.

| Command | Result | What it proves |
|---|---|---|
| <code>npm test</code> in <code>cloudflare/telegram-auth-poc</code> | 25 passed, 0 failed | Node-based Worker verification tests with an in-memory SQLite replay-store adapter. This is not an actual Telegram runtime test. |
| <code>npm test</code> in <code>poc/telegram-serverless</code> | 5 passed, 0 failed | Provisioning logic with mock KV and caller contexts. It does not prove platform-verified init data or real KV access control. |
| <code>node --input-type=module -e 'import probe from "./tgcloud/tasks/cryptoProbe.js"; await probe()'</code> in <code>poc/telegram-serverless</code> | All API checks and RFC 4231 case 1 passed | Node.js only. |

The Worker unit suite covers a valid signature; incorrect and missing signatures; expired and future timestamps; duplicate nonce and update ID; modified body and body digest; method, path, and query changes; content type; body size; update-ID mismatch; missing and unknown key; current/previous-key rotation; retired-key rejection; and checking that the key is not echoed in responses.

The provisioning unit suite covers missing user identity, repeated unauthorized attempts, one successful owner provision, a repeated owner provision, and malformed key material.

## Actual local Worker runtime

The command sequence was:

1. <code>npm run poc:prepare-local</code>
2. <code>npm run dev -- --ip 127.0.0.1 --port 8787 --persist-to .wrangler/phase1-clean</code>
3. In a second terminal, <code>npm run poc:test-local</code>

Result: **FAIL**. The first signed request returned HTTP 503 with <code>replay_store_unavailable</code>; Wrangler reported an internal Durable Object error. The test only used a synthetic update ID and fixed POC marker. The ephemeral local key file was deleted after the attempt. The standalone Durable Object runtime probe accepted a first claim and rejected a duplicate, but the integrated Worker path remains unverified locally.

## Temporary Cloudflare preview Worker

The installed Wrangler version was <strong>4.173.1</strong>. The Worker was deployed and then redeployed without a key using the isolated config directory and output-filtering wrapper:

<code>node scripts/wrangler-safe.mjs --workers-url deploy --temporary --config wrangler.toml</code>

No production database, bucket, queue, or secret is bound. The public development Worker URL is:

<https://chitoproject-phase1-telegram-auth-poc.smart-amaryllis.workers.dev>

No claim URL or temporary credential was recorded or disclosed. The preview is temporary and follows Cloudflare’s 60-minute claim window; no claim was made. Cloudflare’s temporary preview docs list Worker deployments and Durable Object bindings/migrations as supported capabilities, and recommend Wrangler 4.102.0 or later: [Claim deployments](https://developers.cloudflare.com/workers/platform/claim-deployments/).

Remote unauthenticated checks against <code>/internal/telegram/update</code> passed:

| Request | Expected | Result |
|---|---:|---:|
| GET on the exact path | Reject method | 405 |
| POST without signature | Reject | 401 |
| POST with query string | Reject exact path | 404 |
| PUT on the exact path | Reject method | 405 |

The temporary account did not have a Worker HMAC secret configured. <code>wrangler secret put HMAC_CURRENT_KEY_HEX</code> failed in the isolated Wrangler context; <code>wrangler whoami</code> reported <strong>unauthenticated</strong>. No secret was embedded as a variable or deployed source. Consequently, a remote valid-HMAC acceptance and remote replay-store test were not run.

## Actual Telegram Serverless runtime and end-to-end status

The command <code>npm run status</code> in <code>poc/telegram-serverless</code> reported <strong>Not linked to a bot yet</strong>. Therefore these were not run:

- <code>npx tgcloud run tasks/cryptoProbe '{}'</code> on Telegram’s runtime.
- A real development update through the handler.
- Real Mini App owner provisioning with platform-verified <code>ctx.initData</code>.
- Telegram Serverless SDK <code>fetch</code> signed request to the Worker.
- A correct-signature remote acceptance or complete remote negative-test matrix.

Do not use production bots, fabricated <code>--ctx</code> data, or any secret embedded in source to bypass these gates.

## Required negative-test matrix

| Case | Local Node Worker suite | Remote temporary Worker |
|---|---:|---:|
| Correct signature | Accepted | Not run; Worker secret unavailable |
| Incorrect signature | Rejected | Not run |
| Missing signature | Rejected | Rejected (401) |
| Expired timestamp | Rejected | Not run |
| Future timestamp | Rejected | Not run |
| Duplicate nonce | Rejected | Not run; local integrated Durable Object path failed |
| Duplicate update ID | Rejected | Not run; local integrated Durable Object path failed |
| Modified request body/digest | Rejected | Not run |
| Modified HTTP method | Rejected | Rejected (405) |
| Modified path/query | Rejected | Query rejected (404); alternate path not run |
| Missing key / unknown key ID | Rejected | No key configured; correct-signed request not run |
| Current and previous key during rotation; retired key | Accepted, accepted, then rejected | Not run |
| Unauthorized provisioning | Mock test rejected | Not run on actual verified Mini App |
| Repeated provisioning | Mock test rejected | Not run on actual verified Mini App |

## Interpretation

The Node tests establish protocol logic against test doubles. They do not satisfy the requested actual Telegram runtime or signed end-to-end proof. Since a missing documented secret-store guarantee is a hard security gate and the Worker has no key, Phase 1 is **BLOCKED** and option A must not be selected.
