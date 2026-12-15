# P3.5-ADM-4A — Execution diagnostics

Baseline: `3050f92d160bd506e3e125528ef1ee1e3c203918` (merged #313).
Scope: DBG-F1–F4, F6, F8 in P35_ADM_Development_Plan_v1. ADM-DEC-07
requires actual recorded decisions and measurements, not inferred reasons.

| Requirement | Implemented evidence | Regression evidence |
|---|---|---|
| DBG-F1 | Scoped active/unresolved and historical operation/Task keyset pages, refresh, stored status, priority, executor and version. | Actual enqueue/claim/completion, 33-row keyset, Task creation/cancellation. |
| DBG-F2 | Recorded P0/P1/P2 class and policy, requested and retained reserved units, configured capacity and P0 reserve. | Actual competing scoped claims and shared pool isolation. |
| DBG-F3 | Selected mode, selection generation, presence revision, Background epoch and actual lifecycle events, including outgoing switch without sibling identity. | Real Background entry, return and switch. |
| DBG-F4 | Current/historical preparation epochs, frozen conversation boundaries, owner watermarks, critical updates, stored ALIGN-01 decisions/reasons and partial pin comparisons, certificate and actual scheduler ready row, recorded procedure authorization and safe-stop checkpoint evidence. | Actual empty-epoch preparation, stage stream and readiness owner; existing ALIGN-01 and checkpoint suites retained. |
| DBG-F6 | Exact scoped operation dependencies and statuses, claim/attempt event stream sequence, durable outbox observation, retained diagnostic attempt and duration. | Actual prerequisite, claim, completion and reservation release. |
| DBG-F8 | Scoped model budget windows, accounted vs reported tokens, active reservations, P0 headroom where scope complete, actual dispatch denial and measured invocation duration. | Real registered model accounting with deterministic fake transport and hard-budget denial. |

## Existing ownership and deployment

Open the existing local dashboard with a scoped **inspection** session.
Select Execution diagnostics, then Queue & operations, Lifecycle &
alignment, or Resources & budgets. Only the visible view is refreshed;
each sequential read cycle schedules the next after five seconds.
Explicit Refresh is available. The operation UUID selector and exact
dependency links open stored detail. Historical pages do not grant any
execution authority.

Reuse the fixed `inspection_views._VIEWS` projections, the existing
`_diagnostic_refs`, exact operation event stream identity, the existing
ALIGN-01 projection extracted from `subsystem_inspection.inspect_alignment`
without changing CLI authorization, and `execution_budgets.window_projection`
and `model_admission.dispatch_metadata`. Read owner tables in short,
bounded inspection transactions. No new scheduler, owner, migration,
worker, model invocation, resource policy, dependency evaluation or
automatic action. No cancel/retry/selection override. ADM-4B owns actual
autonomous selection decisions, recovery monitoring and authorized actions.

## Queue and operation evidence

The active/unresolved operation page includes queued/running/retry,
cancel/suspend requests, suspended, blocked and unknown-outcome records.
Completed, failed and cancelled operations are historical. The Task
page separately classifies stored USER_CONFIRMED, AGENT_VERIFIED and
CANCELLED as historical; other Task states remain visible. These are
stored classifications, not current evidence eligibility or task
actionability. P0/P1/P2 belong to Operations, not Tasks. The keyset
order is latest updated timestamp and ID, not actual scheduler ordering.

The detail read projects exact dependency IDs, observed status/version,
actual requests and retained reservations, configured capacity and P0
reserve, operation epoch/selection/claim version, attempt/lease times,
effect state and presence-only result/checkpoint/error references.
Worker IDs, free-text errors, parameters, result content and actual
checkpoint references are not exposed. An unknown external effect may
retain reservations without a live claim; a request is not a stop ACK.
Durable operation events use actual stream order and selected numeric
claim/attempt fields. Retained observations display actual reason,
outcome, duration, attempt and trace ID. No inferred causal ordering,
retry decisions, readiness, worker liveness or missing skip reason.

## Lifecycle and alignment

Mode is derived from the exact selected instance row (INACTIVE when
not selected). Actual mode/presence/selection events show only this
instance's transition. A selection event is stored on the destination;
the outgoing event is projected only if the previous instance exactly
matches this scope, with previous generation and INACTIVE result, no
sibling identity, new generation, epoch or presence data.

Preparation and readiness are separate records. The epoch view exposes
stored stage/status, supersession, captured conversation count, alignment
scan count, certificate counts and actual P0 ready row. A current epoch
match, READY stage and retained certificate/ready record do not establish
task, capability, source, role, lease or admission authority. Existing
ALIGN-01 metadata includes actual task findings, reason, recorded priority
rank, task/run version comparisons and recorded Goal/dependency pins.
Current watermarks are shown against the frozen target, not reconstructed
historic values. Stage transitions use actual preparation stream sequence,
including known typed owner failure reasons; arbitrary payloads, private
quotes and critical-update owner_ref are withheld. No fresh alignment
or readiness evaluation occurs. The existing late historical fence is
preserved for alignment reads.

## Resource and budget semantics

Show only pools with requests/reservations in the inspected instance.
Pool capacity and P0 reserve are configuration, whereas the summed
reservation units come from exact local reservation rows, including
retained unknown outcomes. Shared occupancy and remaining global pool
capacity are withheld; subtraction of local occupancy would be incorrect.
No CPU/GPU/memory hardware utilization is measured. Unrecorded scheduler
resource skips are NOT_RECORDED, not inferred from the current pools.

Budget rules target only the inspected scope; sibling INSTANCE and
OPERATION rules are omitted. Global/provider/profile/workload rule
projections expose this instance's contribution, never complete shared
totals or shared remaining capacity. Reuse existing accounting window
math. Hard/non-P0 remaining is available only for complete known scopes;
unknown accounting is not zero. Meters appear only for complete known
accounting and a positive hard limit; capped visual percentage does not
replace exact accounted amount. Reserved input/output bounds and
provider-reported token counts are separate. Recent dispatches expose
actual capacity/budget rejection, status/reason, soft-limit count,
measured invocation duration and policy revision. No arbitrary budget
finding JSON or sibling usage. A rejected request is not consumption.
No comprehensive hardware monitoring or new cost estimate.

## API and bounds

All endpoints are inspection-only and reuse the ADM-3A concurrent
four-read limit, session guard, live-bound consent, audited owner scope,
post-read browser-handle check and sanitized HTTP failures. Request
models forbid arbitrary scope, SQL, filter columns and extra fields.
No browser persistence, no runtime owner mutation, and no presence
activity. Clear displayed state on read failure, denial, logout or
navigation; abort obsolete reads. Multi-read views can observe
concurrent changes and are not atomic historical snapshots.

- POST /api/v1/admin/execution/queue: 32 rows, timestamp/UUID keyset,
  fixed operation/Task and active/history selection.
- GET /api/v1/admin/execution/operations/{operation_id}: exact scoped
  operation, 200 dependency records, 64 resource records, latest 100
  operation events, up to 100 diagnostics and 32 checkpoint records.
- GET /api/v1/admin/execution/overview: 32 transitions, 20 epochs,
  32 associated resource pools.
- POST /api/v1/admin/execution/alignment: positive decimal epoch and
  optional task cursor, 32 checks, 20 critical updates, 32 conversation
  ranges and 32 stage events.
- POST /api/v1/admin/execution/budgets: 16 rules per page, revision
  pinned continuation (changed policy resets to first page), latest
  32 dispatches. Decimal strings preserve large counts and revisions.

Every truncation is explicit. Existing page bounds and statement/lock
timeouts apply; expensive aggregate queries can fail closed rather
than block the UI indefinitely.

## Validation / rollback

```sh
pytest -q tests/test_admin_execution.py tests/test_admin_turns.py \
  tests/test_phase0_operations.py tests/test_phase4_preparation.py \
  tests/test_p35_f4d_integrated_accounting.py
cd dashboard
npm test
npm run build
```

Local Node v22.16.0: all three new frontend helper tests passed.
Targeted strict TypeScript 5.8.3 check passed (NodeNext module/resolution,
ES2022, allowImportingTsExtensions, local Node types). Tested files match
Git blobs `475c9f4cb65cf628b369ed03ac04ef325bc81bc4` (execution.ts) and
`7ae1754780fab47661fb465297e08e709a97dacb` (execution.test.ts), at
`2d62009657d7b350c6657ffe51e2df697c6cc045`. Full checkout DNS failed;
Psycopg and React build dependencies unavailable locally. New PostgreSQL/
HTTP tests, affected domain suite, full dashboard build and manual
browser/host acceptance remain pending. No production DB or actual
provider calls.

Rollback: no migration. Revert additive views and shared read projection
extraction, restart dashboard launcher deliberately. No historical owner
records rewritten. Disposition: implementation candidate, acceptance
BLOCKED pending exact-head CI and browser/host checks. No independent
gate closure. ADM-4B is next.
