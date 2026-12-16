# Security boundaries

- Treat the code, configuration, route destinations and operator as trusted.
  Signature verification authenticates Slack, **not authorization for a user's
  business action**. Backends must authorize users and validate operations.
- Restrict secret/config/spool directories to the service account. CLI uses
  `umask(077)` for newly created files; it does not fix insecure existing files.
  Do not commit local/, database files or credentials.
- Stored raw payloads can contain PII and capability URLs such as `response_url`.
  They are not encrypted by this application. Use encrypted local storage,
  restricted backups and an explicit retention policy. Do not dump raw rows
  into logs, tickets or CI artifacts.
- The public adapter is Python's small single-threaded HTTP server, not a
  production ingress stack. Keep it loopback-bound behind a separately reviewed
  TLS proxy with request/header/body timeouts, buffering, rate/concurrency
  limits and access-log redaction. Body reads have a two-second socket timeout;
  this alone is not comprehensive slow-client protection.
- HTTPS routes are operator configured. No destination is derived from the
  payload. This is **not** a complete SSRF defense against malicious config,
  DNS rebinding or a compromised trusted backend. Enforce outbound network policy.
  Redirects, query strings, URL credentials and non-443 route ports are refused.
- Signatures expire after a five-minute clock window. Captured signed requests
  inside that window remain authentic; database dedup suppresses only identical
  timestamp/body combinations while their rows remain. Keep clocks synchronized.
- Use an internal backend Bearer credential distinct from the Slack signing
  secret. Forwarded data still contains user-supplied content and may contain
  Slack-provided capability URLs; only send it to trusted backends. Backends
  must not treat arbitrary payload URLs as safe fetch targets.
- SQLite is single-host and requires a local persistent filesystem. Container
  ephemeral storage, network filesystems and horizontally scaled replicas are
  not supported delivery architectures. Database loss also loses dedup history.
- The queue caps all rows, including terminal states. Capacity/disk/lock errors
  return 503, never a false success. This does not guarantee Slack will retry a
  failed interaction; alert and investigate failures rather than assuming it.
- Only metadata IDs/states/status classes are logged by the worker. The gateway
  sends no request bodies or backend responses to logs. Supervisors/proxies must
  enforce equivalent redaction.

No production security or compliance certification is claimed.
