# Verification evidence

## Local results — 2026-12-16

- Python 3.12.3 on the controller: **28 tests passed**.
- Python 3.14.4 in Ubuntu 26.04 Docker: **28 tests passed**.
- Container execution used UID 65532, read-only root, a bounded temporary /tmp,
  all capabilities dropped, no-new-privileges and `--network none`.
- Docker build and CLI help smoke check passed. Test containers were removed
  automatically; the local image/build cache remains.

These results establish local lab behavior only. No real Slack app, cloud
function, company backend or company source file was modified.

Tests exercise real SQLite transactions and temporary loopback HTTP servers,
not a live Slack workspace or corporate backend. All signing secrets/tokens in
tests are synthetic and cannot authorize real services.

Coverage includes raw-body signature/timestamp failure, app/team allowlists,
malformed/unsupported interactions, prefix selection, payload-URL isolation,
configuration validation, durable restart/dedup, queue saturation, concurrent
duplicate intake, lease recovery/stale-owner protection, retry exhaustion and
HTTP ACK after commit. The actual urllib sender is tested against a loopback
fixture for backend 503-to-204 recovery, raw form preservation, Bearer credential
and stable idempotency header. A separate HTTP fixture checks redirect refusal.
HTTP fixture routes bypass the production HTTPS-only configuration loader only
inside tests; no CLI option enables HTTP destinations.

The disposable Docker test runs without host mounts or published ports, with
no external network, non-root UID, read-only root filesystem and temporary /tmp.
The local HTTP ACK test checks elapsed time under three seconds under test load;
this is not proof of production latency or behavior under saturation.

Not yet verified: real Slack app delivery/retry semantics, external HTTPS/TLS
integration, cloud deployment, sustained load, disk/power-loss fault injection,
operational retention/recovery and business-side exactly-once effects. SQLite
reopen tests show persistence across connection restarts, not all hardware or
filesystem failure modes. CI configuration alone does not establish a passed
remote run.
