# Operations runbook

## Before any real deployment

The delivered artifact is a local lab. Review public-ingress suitability, TLS,
rate limiting, secret injection, storage encryption/backup and monitoring before
integrating with a real Slack app. Keep service processes unprivileged. No cloud
deployment, paid resources or changes to an existing Slack app are automated.

Use Python 3.10+ with SQLite and a local persistent spool directory. Install CA
certificates for HTTPS backends. CLI loads secret files at startup; restart
intake/worker together after reviewed configuration changes. Secret-file paths
are literal paths, not shell expansions. Use absolute paths in configuration.

Run one receiver and one supervised worker per lab spool. Binding to anything
other than loopback requires explicit CLI configuration; do not expose the
standard-library server directly to the internet. The deployment must buffer and
bound requests at a proxy, and maintain an accurate system clock.

## Request contract

Only POST `/slack/interactions` with `application/x-www-form-urlencoded` and one
`payload` field is accepted. The body limit is 64 KiB. Exactly one Content-Length,
Content-Type, Slack timestamp and signature header must be present. Chunked or
compressed request bodies are not supported by this adapter.

| Status | Meaning |
| --- | --- |
| 200 | Durable local row exists, including a duplicate; not backend completion |
| 400 | Malformed headers/form/JSON |
| 403 | Signature/timestamp or app/team rejected |
| 404 | Unknown HTTP path |
| 413 / 415 | Body limit or media/encoding rejected |
| 422 | Unsupported interaction or unknown route |
| 503 | Spool capacity, lock, disk or local storage failure |

`GET /healthz` only proves receiver liveness, not worker health, capacity, disk
durability or backend reachability. Slack UI acknowledgement and backend success
are distinct. Monitor pending age, sending leases, dead rows, free disk and
process health; these metrics are operator responsibilities, not implemented
as a monitoring stack here.

## Delivery and failure handling

Worker requests keep the original form body, use `Authorization: Bearer ...`
and an `Idempotency-Key`, and never forward Slack signature/timestamp headers.
Only explicitly configured HTTPS port-443 backends are accepted by config.
Environment proxy variables are ignored. Redirects never forward the credential.
The five-second HTTP socket timeout is not a strict end-to-end wall-clock bound
for DNS or a malicious slow peer; use egress controls and process supervision.

A 2xx response means accepted by the backend; gateway code cannot prove the
business operation completed. Return an appropriate response only after the
backend has durably accepted/deduplicated the operation. Network errors, 408,
429 and 5xx retry; other non-2xx statuses dead-letter. Five claims maximum include
crash recovery. Unhandled worker errors exit the worker; a supervisor may restart
it and a lease expires after 45 seconds. Backend idempotency is essential even
when a timed-out send actually succeeded.

Inspect metadata only (never body) on a restricted machine:

```sql
SELECT state, count(*) FROM jobs GROUP BY state;
SELECT id, route, attempts, result FROM jobs WHERE state='dead';
```

No automated dead-letter replay is supplied. Do not edit job IDs or re-sign old
payloads to force retry. Investigate the business effect first; a separately
reviewed recovery must preserve its idempotency identity.

## Retention, capacity and configuration changes

Default capacity is 1000 total rows, not 1000 pending rows. Terminal rows retain
raw payloads and dedup history; there is deliberately no silent expiry or purge.
The raw-body bound is not a disk quota: SQLite/WAL overhead also consumes space.
This lab will eventually refuse new rows until an operator performs a reviewed
retention/archival action. There is no production retention scheduler in scope.

Stop intake and worker before a retention or queue migration operation, back up
SQLite coherently using its backup API or a stopped/checkpointed database, and
review payload privacy. Preserve pending/sending work and business idempotency
records. Dropping old rows removes their dedup history; filesystem encryption
and removal of backup copies require separate policy.

Pending rows store route names, not destination snapshots. Changing a route's
URL/token retargets existing work. Drain or explicitly review pending/dead work
before such changes. A removed route becomes dead; restoring the name does not
automatically replay terminal rows. Do not change team/app allowlists while
unreviewed old work remains.
