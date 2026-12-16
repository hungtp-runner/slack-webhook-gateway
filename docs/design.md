# Design and source separation

The prior HTTP gateway verified Slack signatures, routed callback prefixes and
forwarded requests through a daemon thread. The separate relay directory also
described a larger HTTP-mode Node/Bolt/admin system; it did not provide an
executable Socket Mode implementation for reuse. This project intentionally
does not reproduce that system or claim its deployment evidence.

This new implementation separates intake from delivery:

1. Size/header checks precede reading a bounded request body.
2. Raw-byte signature and timestamp validation precede parsing.
3. Team/app allowlists and supported interaction types precede routing.
4. One SQLite transaction deduplicates, checks capacity and commits work.
5. Intake ACKs without waiting for the backend.
6. A separate worker leases a row, delivers, then records a terminal state or
   next attempt. Crashed claims become eligible again after 45 seconds.

Queue IDs hash the timestamp and raw body. They are stable for identical Slack
request retries, but not a substitute for domain-specific event IDs. A backend
may succeed while the worker fails before marking success. A recovered lease
can therefore deliver again; consumer-side idempotency is mandatory.

SQLite was selected for an inspectable single-host lab, not as a claim of
cloud-scale architecture. Intake and workers must share one local disk; use an
external durable queue and appropriate worker leases for a distributed design.
The default worker is single-process. Claims and owner-checked updates avoid
simple duplicate claims/stale writes, but do not promise exactly-once effects.

Retries consume a maximum of five claims, including claims lost to process
crashes. Retryable outcomes are network errors, 408, 429 and 5xx. Other non-2xx
statuses, including redirects, dead-letter immediately. Backoff is deterministic
2/4/8/16 seconds between five attempts; there is no jitter or Retry-After support.
This is a deliberately bounded lab policy, not a universal provider policy.

Prefix configuration must use unique names/prefixes and end prefixes in `_`.
Overlapping prefixes resolve deterministically to the longest match. Block
buttons route by `actions[0].action_id`; shortcuts route by `callback_id`.
Modal validation/update responses require a different synchronous handler.

All examples use synthetic identities and reserved example domains. Source
company repositories are read-only references, with no copied deployment
configuration, history or credentials.
