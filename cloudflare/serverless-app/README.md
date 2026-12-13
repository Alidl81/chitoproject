# ChitoProject Serverless App (development scaffold)

This separate Worker is reserved for the migration candidate. It is not the existing checkout proxy and is intentionally configured with `APP_MODE=disabled`. Its webhook handler is a fail-closed inbox/queue ingress foundation; it does not yet execute the Python business workflows. The queue consumer acknowledges only missing/already processed inbox rows; pending updates are retried up to the configured cap and sent to a DLQ, while their D1 rows remain available for recovery.

The D1 schema migration is generated from the SQLAlchemy metadata for all 24 existing tables. It creates schema only; it does not read or import the VPS database or uploaded files. The generated D1 database must remain a development database until a verified, non-destructive data migration is designed.

`PAYMENT_MODE=manual_card` and `ZARINPAL_ENABLED=false` are set in development configuration. Existing ZarinPal code and records in the Python application remain untouched. Manual payment secrets are not present in this repository. Do not enable this Worker or point Telegram at it until business-flow parity, private file storage, owner authorization, and end-to-end tests are complete.

## Local checks

From this directory:

```powershell
npm test
npm run check
```

The webhook queues an update only after a D1 inbox insert. The unique `(platform, update_id)` constraint makes retries idempotent. If Queue handoff fails after D1 insertion, the handler returns `503`; a Telegram retry can safely enqueue the existing pending row again.

## Deployment constraints

- Use only the development Worker, a separate empty D1 database, and free-tier Queues.
- Do not bind the checkout Worker, production databases, file stores, queues, or secrets.
- R2 is not configured because account activation requires a subscription checkout and can expose the account to paid overage. Private file workflows remain blocked until an explicitly approved free-tier-safe storage plan is available.
- The main bot webhook remains unchanged while this scaffold is disabled.
