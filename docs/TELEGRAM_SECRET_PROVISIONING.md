# Telegram Serverless Secret Provisioning — Phase 1

**Status: BLOCKED.** The owner-only endpoint is an isolated POC scaffold. Do not provision a shared HMAC key into Telegram KV for production or treat the current POC as approved for deployment.

## Proposed one-time Mini App flow

The POC is under <code>poc/telegram-serverless</code>.

1. The owner opens the Mini App in the dedicated development bot.
2. The browser sends the entered HMAC key and key ID through the official Mini App Serverless call.
3. Telegram verifies init data before invoking the endpoint. The endpoint requires <code>ctx.initData.user.id</code> to equal the configured numeric owner ID.
4. The endpoint stores an active key record in Telegram KV using <code>compareAndSwap(key, null, value)</code>. A second provision attempt fails atomically.
5. The endpoint returns only the key ID and success status. It never returns the secret, writes it to logs, or includes it in source code.
6. The update handler reads the key server-side with a consistent KV read, signs a minimal update envelope, and sends it through SDK <code>fetch</code>.

The public configuration currently has owner ID <code>0</code> and an invalid placeholder Worker URL. These are deliberately unusable defaults, not credentials. The owner ID must be set locally in the isolated POC before any endpoint run.

The Mini App form holds the entered key in browser memory until submit, clears the input, and loads no third-party code other than Telegram’s official Mini Apps script. The endpoint does not return the key. This transient browser exposure is part of the threat model and is not equivalent to a hardware-backed owner secret-entry device.

## Implemented and tested locally

The implementation rejects a missing verified user, rejects non-owner IDs, counts unauthorized attempts without storing the supplied key, accepts one well-formed 32–64 byte hex key from the configured owner, returns only the key ID, and rejects repeated or malformed provisioning.

The local unit command <code>npm test</code> in <code>poc/telegram-serverless</code> reports 5 passing tests. Those tests use a mock KV. They do not prove Telegram's verified init-data behavior, actual KV persistence, or endpoint access controls.

Do not test the owner endpoint using <code>tgcloud run ... --ctx</code>: the CLI context is caller-supplied and is not verified platform init data. The real Mini App endpoint has not been exercised because the POC CLI status reports no linked bot.

## KV threat model

Telegram documents KV as persistent and exposes it through the SDK to project modules. The documentation describes atomic <code>compareAndSwap</code>, increments, value-size constraints, and consistent reads. It does not document KV as a secret manager, nor does the reviewed reference establish at-rest confidentiality, per-module access controls, or an isolation boundary that prevents other deployed project modules from reading the key.

| Threat | Current protection | Remaining gap |
|---|---|---|
| Unauthenticated browser caller | Platform verifies init data before endpoint code runs. | Not tested on an actual bot in this POC. |
| Non-owner Telegram user | Explicit numeric owner check; generic rejection; denial counter. | Owner ID is still the placeholder value. |
| Concurrent/repeated owner requests | Atomic compare-and-swap permits only first write. | This is one-time initial provisioning, not a fully implemented rotation endpoint. |
| Secret returned by endpoint or written to application logs | Endpoint returns only key ID and does not log the key. | Mini App input is briefly present in browser memory. |
| Other project code or a compromised deployment | No source-code secret; only server-side KV reads in the handler. | All project modules can use the SDK KV surface; no documented per-module ACL or secret-only capability. |
| Platform/account-level access or storage compromise | No additional application-level protection. | The reviewed Telegram docs do not specify KV confidentiality or secret-manager guarantees. |

Under the task’s hard security requirement, the documented controls are insufficient to establish that Telegram KV is a confidential application key vault. Therefore this integration is **BLOCKED** pending an explicitly documented and approved secret store or a revised architecture with equivalent protections. Do not silently downgrade the requirement to “private because the browser cannot call KV directly.”

## Cloudflare side

The development Worker was deployed using Cloudflare’s temporary preview workflow. Its HMAC key is not configured. A <code>wrangler secret put HMAC_CURRENT_KEY_HEX</code> attempt using the isolated temporary-account CLI context failed because Wrangler reported itself unauthenticated. The preview workflow successfully deployed the Worker and SQLite Durable Object migration, but it did not provide an authenticated secret-write path for this run.

The Worker therefore fails closed for signed requests until a secret is configured through an authorized secret-management path. No secret was put in Wrangler variables, source files, command output, Git, or chat. No permanent Cloudflare login or temporary account claim was made.

## Rotation design

The Worker protocol accepts current and previous key IDs concurrently. A safe rotation, once secret storage is approved, is:

1. Install a new Worker current key while keeping the old key as previous.
2. Atomically update the Telegram-side keyring so the new key is active and old key is previous.
3. Confirm requests use the new key ID.
4. Remove the old Worker key and Telegram previous key after the overlap window.

This is protocol support only. No real key was provisioned, and the Telegram POC implements only one-time initial provisioning today.
