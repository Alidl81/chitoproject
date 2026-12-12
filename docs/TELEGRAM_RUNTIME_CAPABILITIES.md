# Telegram Serverless Runtime Capabilities — Phase 1

**Reviewed:** 2026-12-12
**Official reference:** [Telegram Serverless documentation](https://core.telegram.org/bots/serverless/) (page reports recent changes through 2026-12-08)

## Documented runtime surface

| Area | Officially documented capability | Phase 1 consequence |
|---|---|---|
| Runtime | Isolated V8 execution of JavaScript modules. Runtime imports are limited to the platform SDK and project modules. There is no filesystem or npm package loading at runtime. | The POC uses only project modules and the SDK. No standalone crypto package was added. |
| Outbound HTTP | SDK <code>fetch</code> is the documented outbound HTTP path. | The update handler calls SDK <code>fetch</code> for the Cloudflare Worker. |
| Bot API | The SDK exposes Bot API methods. | The POC only sends a short acknowledgment after a Worker response. |
| Mini App endpoints | An endpoint is called through <code>Telegram.WebApp.Serverless.call</code>; the platform verifies Mini App init data before endpoint code runs. | The provisioning endpoint reads <code>ctx.initData.user.id</code>. |
| Verified identity | <code>ctx.initData</code> is platform-verified. A call with missing or invalid init data is rejected before the endpoint runs. | A locally fabricated <code>--ctx</code> value is not evidence of verified identity and must not be used to approve provisioning. |
| KV and cache | The SDK documents persistent <code>kv</code> and evictable <code>cache</code>; both are available to project modules. <code>kv</code> supports atomic operations such as <code>compareAndSwap</code> and <code>incr</code>. Reads may be stale unless requested consistently. | The scaffold uses <code>compareAndSwap</code> for one-time creation and <code>consistent: true</code> for a current key read. KV confidentiality is a separate unresolved security question; see [TELEGRAM_SECRET_PROVISIONING.md](TELEGRAM_SECRET_PROVISIONING.md). |
| Background tasks | Tasks run outside an update or Mini App call, can be enqueued or scheduled, and have no automatic retry guarantee. Schedules use UTC. | The cryptography probe is a task that logs only capability booleans and the public test-vector result. |
| CLI execution | <code>tgcloud run</code> executes local module code on Telegram Serverless without publishing it, using the selected bot's real platform context and database/Bot API. A supplied <code>--ctx</code> is caller-provided test data, not platform-verified init data. | The crypto task is not run until the isolated project is actually linked to the dedicated development bot. |
| CLI authentication | <code>tgcloud login</code> links the project and stores its CLI credential locally in the project’s ignored <code>.tgcloud/</code> state. | No credential is in the repository. The local status check on 2026-12-12 reported “Not linked to a bot yet,” so no Telegram-hosted task was executed. |

## Cryptography status

The official Telegram Serverless reference does not document <code>globalThis.crypto</code>, <code>crypto.subtle</code>, <code>importKey</code>, <code>sign</code>, <code>getRandomValues</code>, <code>TextEncoder</code>, or HMAC-SHA256 as supported runtime APIs. This is not proof that the APIs are absent; it means their availability cannot be assumed from the documentation.

The isolated runtime probe is in <code>poc/telegram-serverless/tgcloud/tasks/cryptoProbe.js</code>. It checks those APIs and RFC 4231 HMAC-SHA256 test case 1 without printing test key or random bytes.

| Check | Local Node.js 24.19.0 probe | Actual Telegram Serverless runtime |
|---|---:|---:|
| <code>globalThis.crypto</code> | Pass | Not tested |
| <code>crypto.subtle</code> | Pass | Not tested |
| <code>crypto.subtle.importKey</code> | Pass | Not tested |
| <code>crypto.subtle.sign</code> | Pass | Not tested |
| <code>crypto.getRandomValues</code> | Pass | Not tested |
| <code>TextEncoder</code> | Pass | Not tested |
| HMAC-SHA256 RFC 4231 test case 1 | Pass | Not tested |

The local command was <code>node --input-type=module -e 'import probe from "./tgcloud/tasks/cryptoProbe.js"; await probe()'</code> from <code>poc/telegram-serverless</code>. Its result only describes Node.js. The command <code>npx tgcloud run tasks/cryptoProbe '{}'</code> was not run because <code>npx tgcloud status</code> in that same POC directory reported that no bot was linked.

No JavaScript HMAC fallback has been selected. If Web Crypto is unavailable on the actual platform, the fallback must be reviewed as a separately bundled implementation for provenance, constant-time behavior, test vectors, and compatibility with Telegram's module restrictions before any use.

## Commands and result

- <code>npx wrangler --version</code> in <code>cloudflare/telegram-auth-poc</code>: <strong>4.173.1</strong>, satisfying the temporary preview minimum of 4.102.0.
- <code>npm run status</code> in <code>poc/telegram-serverless</code>: <strong>Not linked to a bot yet</strong>.
- <code>node --input-type=module -e 'import probe from "./tgcloud/tasks/cryptoProbe.js"; await probe()'</code>: Node.js checks pass; no Telegram runtime claim is made.

## Security boundary

Only a Telegram-hosted probe on the locally linked, dedicated development bot can establish the runtime result. Until then, the runtime crypto gate is open and the Phase 1 integration remains blocked. Never use a production bot or a fabricated init-data context for these tests.
