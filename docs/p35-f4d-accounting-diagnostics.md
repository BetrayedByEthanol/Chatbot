# P3.5-F4d — Context accounting, budget diagnostics and integrated validation

Base: 84585434217dd142512577a103cede6b11468f97, F4c #260 merged with both exact-head Phase 0 and Phase 1 workflows passing.

## Implementation

- Migration 0124 adds nullable bounded host context allocation to the existing dispatch row, correlated to the precise admission attempt. Reuse final converged Conversation AssemblyTrace components even without diagnostic collection; do not activate retrieval candidate telemetry. Use exact role totals when owner attribution cannot be established; separately record gateway enrichment and schema character counts. Replaced components and retrieval candidates are not counted twice. No raw text, provider hidden reasoning, fabricated per-category tokens, or historical reconstruction. Provider-reported tokens retain independent F4a semantics.
- Registered runtime, structured inference and synthetic probes record allocation; rejected attempts retain candidate allocation, not consumed usage. Trace and context views expose recorded allocations. Historical records remain NULL.
- Existing F1 metadata guard protects inspect budgets (text/JSON CLI). Current policy revision, bounded rule views, fixed windows, local consumption and active reserved components, known reported counts, unknowns, P0 headroom and rejection/soft findings from retained dispatches. Instance/operation rule totals are complete for the scoped instance. Shared rule remaining is withheld: no cross-persona consumption disclosure through an instance inspection credential. Shared findings expose crossing but redact aggregate amount/unknown state. Configuration without budget revision remains unavailable. Rate, currency and physical capacity remain unknown, not zero.
- Existing scheduler, dispatch lifecycle, priority/authority checks and retry behavior remain unchanged. No new scheduler or model pass. Fix non-P0 unknown estimated input classification to match total unknown semantics.

## Evidence and closure ledger

US-155: normalized provider usage and correlation (F4a), durable host-character context composition (F4d), missing usage remains unknown; exact category tokenization and approved rate/currency revisions not implemented.
US-156: versioned configured budgets (F4b), registered inference enforcement/P0 quota and profile slots (F4c), scoped inspection (F4d). Existing tests cover competing reservations, stopped/failed attempts, retries and quota/slot contention. New integrated fake-transport regression covers shared and local rules, actual provider metadata, denial before transport, replay, scope redaction and CLI. Pure context tests cover reconciliation, wrapper, replaced components and fallback. Extend the existing Phase 1 real Ollama smoke (same CI gate) with configured admission, durable allocation, real reported usage, scoped budget read and a subsequent hard-cap denial; no extra provider call required. CI is not target-host performance evidence.

Candidate tests not executed locally: repository DNS and PostgreSQL/Psycopg unavailable. Exact-head CI and review required. F4 implementation slice can be reviewed independently; formal E5 closure is NOT claimed. Target-host measured p50/p95/queue/memory overhead, physical multi-profile GPU contention, deployment-global/non-model quotas, legacy bypass, cross-profile budget fallback, explicit reset-time retry, rate configuration and exact category tokenization remain unresolved. Real OpenAI smoke remains independently blocked; no local-only scope waiver. P4 expansion remains gated by F7 and explicit deployment acceptance.

Decisions: character allocation, not token estimates; use owner observations only when consistent with actual admitted content. Shared rule totals are instance-only in inspection. No deployment quota or pricing values chosen. Migration additive; preserve accounting evidence on rollback.

## CI repair

Initial candidate bf60dd0a16ea513a76dd3c592de3e8c8094e1a9f: Phase 1 passed; Phase 0 had 1 failure, 4146 passes, 14 skips. The integrated budget read passed but CLI JSON serialization failed (exit 4). SQL SUM(bigint) yields numeric/Decimal; normalize integer counts at the budget inspection boundary, preserving NULL and arbitrary-precision integers. Extend regression for empty/populated windows and both output formats. Exact repaired-head CI remains required.
