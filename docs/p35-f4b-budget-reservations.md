# P3.5-F4b — Configurable budgets and resource reservations

Base: ac9b6c24b9dc1261809c404e8bf80aebfe781852, merged F4a #258.
US-156 criterion 1 and reservation primitives for criterion 2; no formal acceptance.

- Execution-owned immutable per-user policy revisions, optimistic replacement,
  idempotent request identity and transactional audit/outbox receipt. Dedicated
  trusted platform source; no inspection credential or conversational authority.
- Global means all registered inference for the owning user, not deployment-wide.
  Provider, profile, workload, instance and individual operation scopes combine
  with request-count and total primary-token limits. Every matching hard cap
  must admit; soft crossings are returned as findings. Windows are fixed UTC
  epoch-aligned periods (60 seconds to 31 days), attributed to admission time.
- One reservation row per existing dispatch, pinned to a budget revision, with
  separately supplied conservative input/output bounds. No guessed tokenizer
  or price. Historical provider counts remain authoritative. Failed/stopped
  unknown components retain the bound; historical unreserved unknown counts
  fail closed for hard token limits. Known actuals replace reserved components;
  provider overages remain visible rather than clipped.
- Reservation primitive must run before transport in the same transaction as
  existing dispatch insertion under the shared user row lock. Denial rolls
  back insertion and reservation. Exact replay does not reserve twice.
  Existing completion and explicit stop are the lifecycle authority; no
  timeout reaper. Completion shares the user lock to serialize accounting.
- Existing operation scheduler already owns configured capacity and P0 reserve
  (execution_resource_pools and fenced operation_resource_reservations).
  No parallel hardware scheduler or change to P2 eligibility.

## Boundaries / follow-up

F4b does not activate the primitive in runtime routing or probes. F4c must
wire admission, conservative bounds, rejected-attempt diagnostics, priority
and P0 protection, and prove integrated concurrent admission and reconciliation. Non-model
operation quotas, deployment-global limits, monetary rates, context breakdown,
read-only budget diagnostics and administrator UI remain outstanding. Legacy
unregistered calls remain outside accounting. The budget policy is not a
cloud disclosure grant. Soft alerts are returned to the trusted caller, not
yet emitted in live diagnostics. Fixed window rules and per-user global scope
are implementation decisions, not deployment-approved quota values.

Migration 0122 is additive; do not drop tables with retained evidence. No
historical usage backfill. Restore/rollback requires preserving policy and
reservation history and reverting application use before schema removal.

Validation: added pure contract tests and PostgreSQL owner/atomic admission/
reconciliation/unknown-usage, concurrent transactions and window/scope tests. Exact-head CI and runtime integration
acceptance outstanding; real OpenAI remains independently blocked.
