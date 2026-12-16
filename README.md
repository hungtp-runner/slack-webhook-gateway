# Slack Webhook Gateway

A standalone, dependency-free Python portfolio lab for authenticated Slack
button/shortcut intake, durable local queuing and bounded backend delivery.
This is a redesigned implementation informed by an earlier gateway, not a
production deployment export. No corporate endpoints, inventories or credentials
are included.

## Flow and guarantees

```text
Slack button / shortcut
  -> TLS proxy (required for public deployment; not bundled)
  -> verify raw-body signature + timestamp + team/app allowlist
  -> validate supported interaction + resolve configured prefix
  -> SQLite commit -> HTTP 200 ACK
                       |
                 separate worker
                       -> HTTPS backend + Bearer + Idempotency-Key
                       -> done / retry / dead
```

- Verify HMAC-SHA256 over the unchanged raw body and reject timestamps more
  than five minutes from local time, following [Slack request verification](https://docs.slack.dev/authentication/verifying-requests-from-slack/).
- ACK only after local commit. Slack requires an ACK within three seconds;
  this lab measures local latency but does not promise a deployment SLA. See
  [Slack interaction handling](https://docs.slack.dev/interactivity/handling-user-interaction/).
- Only one button action per `block_actions` payload, plus `shortcut` and
  `message_action`, are supported. **Modal submissions, Events API, slash
  commands, select controls and Socket Mode are not supported.**
- Route by button `action_id` or shortcut `callback_id`, using the longest
  configured prefix ending in `_`. Unknown routes fail closed.
- Dedup identical timestamp + raw-body requests; queue rows survive restart.
  This is transport-level dedup, not business-operation idempotency.
- Delivery uses an **at-least-once processing model**, not exactly once. A
  backend must persistently deduplicate `Idempotency-Key` before side effects.
  Attempts are bounded and can end in a dead row; eventual success is not
  guaranteed. ACK does not mean completed.

## Run the tests without credentials

Requires Python 3.10+ with SQLite. No pip packages or cloud accounts are needed.

```bash
python3 -m unittest discover -s tests -v
```

The tests use synthetic secrets, temporary databases and ephemeral loopback HTTP
servers. They do not contact Slack or any public/private backend.

For an isolated Ubuntu 26.04 / non-root runtime:

```bash
docker --host unix:///var/run/docker.sock build --label portfolio.project=slack-webhook-gateway \
  -t portfolio-slack-gateway:lab .
docker --host unix:///var/run/docker.sock run --rm --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=32m --cap-drop ALL \
  --security-opt no-new-privileges --label portfolio.project=slack-webhook-gateway \
  portfolio-slack-gateway:lab
```

Build downloads public OS packages; runtime needs no network other than its own
loopback. No ports, host volumes or Docker socket are mounted. The image/cache
remains locally after the disposable container exits. The base digest is pinned,
but apt packages are not frozen to an immutable snapshot.

## Manual lab configuration

Read [security boundaries](SECURITY.md) and [operations](docs/operations.md)
before running a receiver. This is not an internet-ready server.

1. Create an ignored `local/` directory with mode `0700`. Place signing secret
   and backend Bearer token in separate files with mode `0600`, using a secure
   editor or secret manager; do not place real credentials on a command line.
2. Copy [examples/config.json](examples/config.json) into `local/config.json`.
   Replace the synthetic team/app IDs, trusted HTTPS backend and absolute secret
   paths. No example credentials are deployable.
3. In separate terminals, start one intake process and one worker, using the
   same configuration and local persistent spool:

```bash
python3 -m gateway serve --config local/config.json --db local/queue.sqlite
python3 -m gateway worker --config local/config.json --db local/queue.sqlite
```

Intake defaults to `127.0.0.1:8080`; the only receiver path is
`POST /slack/interactions`. `GET /healthz` reports process liveness only.
The Docker default runs tests, not the receiver; no live deployment is performed
by these instructions or CI.

The worker forwards the original form body, with its own backend Bearer token
and stable `Idempotency-Key`; it does not forward Slack signature headers.
Backends authenticate this gateway, not the original Slack request. Response
bodies are ignored and never logged. TLS certificate verification is enabled;
redirects and environment proxies are disabled.

## Scope and evidence

See [design decisions](docs/design.md), [verification](docs/verification.md) and
[operational limits](docs/operations.md). There is no distributed queue, managed
cloud adapter, admin UI, Slack messaging client or automated dead-letter replay.
Shortcuts needing an immediate modal open are outside this asynchronous relay's
guarantees because their `trigger_id` may expire before worker delivery.

## Author

Tran Phu Hung · [hungtp-runner](https://github.com/hungtp-runner)
