# Cloudflare Cost and Quota Report

**Checked:** 2026-12-12 against official service documentation. Limits and prices can change; recheck before provisioning or launch. No Cloudflare account usage metrics, production database size, traffic logs, or file inventory were supplied, so this is a quota-compatibility analysis, not a monthly bill estimate.

## Service limits relevant to ChitoProject

| Service | Free allowance / limit | Paid pricing or limit | What can affect this application |
|---|---|---|---|
| Workers | 100,000 requests/day; 10 ms CPU per invocation; 128 MB memory; 50 subrequests/request; six simultaneous outgoing connections/request; five Cron Triggers/account. | Workers Paid is at least **$5/account/month**, includes 10M requests/month and 30M CPU-ms/month; extra requests $0.30/million and CPU $0.02/million ms. Paid limits include up to 5 minutes CPU/invocation. | Webhooks, API calls, Pages Functions, Cron and queue consumers count as Worker activity. Free 10 ms CPU is a concern for ZIP crypto, bulk reports, or large imports. A configured spending limit can reject all new Worker invocations after the threshold. |
| D1 | 10 databases/account; 500 MB/database and 5 GB/account; 5M rows read/day; 100k rows written/day; 50 D1 queries per Worker invocation; max 2 MB per row/string/BLOB. | Paid: 10 GB/database and 1 TB/account; 25B rows read/month and 50M rows written/month included, then $0.001/million reads and $1.00/million writes; first 5 GB storage included, then $0.75/GB-month. | Full transcript queries, dashboard/report aggregates, and migration imports can consume row quotas. Limit fan-out queries; page large results. Free daily quota exhaustion returns query errors until the UTC reset. A full production DB size and query inventory are prerequisites to selecting Free. |
| R2 Standard | 10 GB-month storage, 1M Class A operations/month, 10M Class B operations/month included; no egress fees. | Storage: $0.015/GB-month until price transition; $0.0185/GB-month for subscriptions beginning on/after 2027-01-01 and for existing subscriptions from 2027-03-15. Class A $4.50/million, Class B $0.36/million. | Customer uploads, project deliveries, generated archives, and retention drive storage and operation use. Free usage applies to Standard. Infrequent Access has separate retrieval charges and a 30-day minimum, so it is a poor default for active project files. |
| Queues | 10,000 operations/day; Free retention is fixed at 24 hours. An operation is counted per 64 KB for each write, read, and delete. | First 1M operations/month included on Workers Paid, then $0.40/million; Paid default retention is 4 days and configurable up to 14 days. | A normally consumed small message costs roughly three operations (write/read/delete); retries add reads. Free capacity is therefore about 3,333 fully processed messages/day before retries and larger-message multipliers. Queue is not the durable archive: use D1 inbox/outbox records and replay after 24-hour expiry. |
| Workflows | 3,000 steps/day; 1 GB-month persisted state; request and CPU quotas shared with Workers Free. | Included in Workers Paid plan; 500,000 steps/month and 1 GB-month included, then $0.80 per additional 100,000 steps and $0.20/GB-month. Worker request/CPU overages can also apply. | Use only for genuinely durable multi-step work such as an archive/payment chain. A step per update could exceed Free quickly; waiting does not consume CPU, but steps/state still matter. |
| Cron Triggers | Five triggers/account on Workers Free; schedules run in UTC. | Up to 1,000 triggers/account on Workers Paid. | A single periodic scanner can process due reminders and cleanup more economically than one trigger per customer/project. Overlapping or missed invocations must be idempotent and recoverable. |
| Pages | 500 builds/month; one concurrent build; 20-minute build timeout; up to 100 custom domains/project. | Pro/Business plan increases build concurrency/count. Static asset requests remain free and unlimited. Pages Functions are billed as Workers. | Keep admin frontend static where possible. Any auth/API logic in Pages Functions shares Workers request and CPU quotas; central Worker API is easier to budget and secure consistently. |
| Telegram Serverless | Official docs currently do not publish a price table or numerical request/compute quota. | Account/platform terms must be checked in BotFather/CLI before reliance. | Do not describe the overall app as “free” based on Cloudflare quotas. Telegram storage, task/schedule behavior, upload limits, and platform terms are independent constraints. |

Official sources: [Workers limits](https://developers.cloudflare.com/workers/platform/limits/), [Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/), [D1 limits](https://developers.cloudflare.com/d1/platform/limits/), [D1 pricing](https://developers.cloudflare.com/d1/platform/pricing/), [R2 pricing](https://developers.cloudflare.com/r2/pricing/), [Queues pricing](https://developers.cloudflare.com/queues/platform/pricing/), [Queues limits](https://developers.cloudflare.com/queues/platform/limits/), [Workflows pricing](https://developers.cloudflare.com/workflows/reference/pricing/), [Cron Triggers](https://developers.cloudflare.com/workers/configuration/cron-triggers/), [Pages limits](https://developers.cloudflare.com/pages/platform/limits/), [Pages Functions pricing](https://developers.cloudflare.com/pages/functions/pricing/), and [Telegram Serverless](https://core.telegram.org/bots/serverless/).

## Free-tier compatibility assessment

The **static frontend** and low-volume Worker/D1/R2/Queues configuration could fit within published Free allowances if the production app is small enough and traffic is modest. That fit is not verified for this project. In particular:

- D1's 500 MB per-database ceiling is a hard design gate. No production export or database size was available, and message history plus JSON metadata may dominate the footprint.
- D1's 5M rows-read/day can be consumed much faster than request counts suggest if list views, stats, or reports scan broad tables. Query patterns need measurement with representative data.
- A Queue's 24-hour Free retention does not meet the application's durability expectations by itself. Keep canonical update/outbox state in D1 and provide a replay/reconciliation job.
- Cloudflare Workers Free allows only 10 ms CPU per invocation. ZIP AES generation, ZIP parsing, bulk import, and large reports require measured CPU/memory, and may need a paid plan or a different bounded design.
- R2's free storage applies only to 10 GB-month Standard and does not guarantee all customer files fit. Need production file inventory and retention policy.
- Queue retries, broadcasts, and large messages increase operation counts. Workflows step and state allowances must also be estimated from the selected workflow design.
- Telegram Serverless price/quota terms are not public in the checked docs. Obtain the actual account terms before representing this as a no-cost deployment.

## Cost drivers and estimation inputs

There is not enough evidence for a defensible monthly dollar estimate. The next estimate requires:

1. Production PostgreSQL database size and per-table row counts (collected locally and handled as confidential data).
2. Monthly and peak Telegram/Bale update counts; average outgoing messages, retries, and broadcasts.
3. Row-read/write query metrics for transcripts, project lists, admin dashboards, and reports.
4. Current uploaded bytes by category, monthly growth, average download count, retention requirements, and archive-generation frequency.
5. Expected Workers CPU time for HMAC, report endpoints, ZIP operations, and migration scripts.
6. Number and expected step/state count of Workflows, plus Queue message sizes, retry rate, and recovery window.
7. Whether a Workers Paid base plan is acceptable if Free CPU/request limits are too tight.

## Quota exhaustion behavior and safeguards

- **Workers:** Free request/CPU/resource limits can make requests fail. On Paid, configure alerts; a spending limit may block all new Worker invocations on the account once reached, including HTTP, Cron, and Queue consumers. Static Pages assets remain available while their requests do not invoke Functions.
- **D1:** Free row quotas are daily and reset at midnight UTC; when exceeded, affected D1 queries return errors until reset. Data remains stored, but dependent requests/processing can fail. Alert before quota and avoid long scans.
- **R2:** Usage beyond included storage/operations is billable on pay-as-you-go. Egress remains free. Apply lifecycle/retention rules only after product and legal requirements are clear; do not delete customer files as a surprise response to cost pressure.
- **Queues:** Throughput caps cause `send`/`sendBatch` to throw `Too Many Requests`; consumer/backlog/retry limits can defer or exhaust work. Free messages expire after 24 hours, so an offline consumer can lose the queue copy. D1 ledger/reconciliation is mandatory.
- **Workflows:** Step/state/request/CPU allowances can be exceeded and billed on Paid or blocked by applicable plan limits. Alert on usage and cap work per project/batch.
- **Pages:** Static asset delivery is free/unlimited, but Pages Functions share Workers quotas. Builds stop at plan concurrency/monthly limits; this affects publishing, not already deployed static delivery.
- **Telegram Serverless:** The current official docs do not state a billing/quota table. Verify live account terms and monitor platform usage once a dev project is provisioned.

## Recommended low-cost starting configuration

1. Begin in a non-production Cloudflare account with one Worker API, one D1 database, one private R2 Standard bucket, the minimum required Queue(s), and static Pages assets. Keep telemetry limited to metadata and never log message bodies, credentials, or file contents.
2. Keep incoming/outgoing update ledgers in D1; treat Queues as delivery/processing transport. Build idempotent replay/reconciliation before relying on queue consumers.
3. Prefer a single Cron scanner for due reminders, cleanup, and retry recovery. Store deadlines in UTC; format user-facing times in `Asia/Tehran`.
4. Add Workflows only where persisted multi-step execution is required and show expected step/state costs.
5. Keep R2 private and use authenticated downloads; measure byte storage and operation counts before enabling archive retention policies.
6. Use Workers Free only for a measured low-volume pilot. Move to Workers Paid if CPU, D1 size/query volume, queue retention, or reliability needs exceed Free; budget at least the $5/month account base plus D1/R2/Queue/Workflow overages.
7. Configure usage alerts and a carefully chosen spending limit only after evaluating its account-wide failure mode. Recheck all rates and quotas before deployment.

**No billable resource was created and no paid service was activated.**
