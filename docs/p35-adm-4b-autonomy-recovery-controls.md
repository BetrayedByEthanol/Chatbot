# P3.5-ADM-4B — Autonomous selection, recovery and authorized controls

Baseline: `e6496e8935e2821e361795f34ba801fde1677d55` (merged #314).
Scope: DBG-F5, F7, F9 in P35_ADM_Development_Plan_v1. ADM-DEC-07
requires observed decisions; no extra inference or explanation pass.

| Requirement | Implementation evidence | Regression evidence |
|---|---|---|
| DBG-F5 | Scoped actual P2 task admission events, Goal-owner staged assessments and job status, recorded preference/displaced candidate claim proof, ALIGN-01 blocked/review reasons and producer polling timestamps. | Actual Goal and Procedure selection, actual preference vs withdrawn preference and actual alignment rejection. |
| DBG-F7 | Durable cancellation/suspension/checkpoint/recovery/resume/reconciliation events, recorded outcome vocabulary, unresolved claims and retained reservations including unknown external effects. Existing ADM-4A exact operation detail remains available. | Real cancel request vs worker ACK, selection revocation recovery, external quarantine and separate trusted reconciliation. |
| DBG-F9 | Exact authenticated application target read, preview, confirm, receipt; existing CANCEL_TASK, CANCEL_OPERATION and RESUME_OPERATION only. | Real owner HTTP tests for stale/foreign/unsafe denial, cross-binding denial, replay, preserved attempts/generation and cancellation outcomes. |

## Inspection

Connect with an existing scoped inspection credential. Execution diagnostics
now contains **Autonomy & recovery**, with the existing five-second visible
view refresh, scope/consent checks, and links to exact operation detail.
No inspection action can claim, cancel, resume, reconcile or run evaluation.

GET /api/v1/admin/execution/monitor reuses the bounded audited ADM-4A
read boundary. The latest 32 selection records, 32 alignment findings,
32 arbitration proofs, 64 recovery events, 32 unresolved operation rows
and 20 epoch poll records are independently bounded with explicit
truncation. Counts and revisions remain decimal strings where necessary.
These are read-time projections, not an atomic historical snapshot.

A TASK_ADMITTED row requires an actual trusted Background producer
operation.queued event and exact scoped P2 authorization/task association.
An approved stage with no queue event is not selected. GOAL_STAGED
uses the actual Goal-owner job, including reviewed-gap reference if
recorded. A job may exist before P0 admission. Current job/operation
status is separate from original selection time. Claim preference proof
requires actual operation.claimed arbitration and exact scoped displaced
operation and preference event IDs. ALIGN-01 findings remain historical
alignment rejections/review, not an invented scan rejection. Polling
timestamps do not prove a candidate was considered or a worker is alive.
Other per-candidate scan/skip reasons are NOT_RECORDED. No new producer
instrumentation, evaluator or scheduler decision is added.

Recovery shows exact owner event type, stream sequence, event identity,
recorded time and typed outcome (fixed transition vocabulary or recognized
status in recovered/reconciled payload). It never exposes arbitrary
failure reason, worker identity, evidence_ref, result or checkpoint
contents. Outstanding request state is not a stop acknowledgement;
expired leases are observations, not proof recovery ran. Unknown
external outcomes can retain reservations with no live worker lease.
Reconciliation remains a separate existing trusted owner path, not a
button in this slice. No recovery invocation occurs in the read view.

## Authenticated controls

Disconnect inspection and connect using **Application · operational
controls** with the existing selected-instance application credential.
This does not change application-session privileges. Runtime operator,
configuration, lifecycle and inspection sessions cannot invoke these
endpoints. Existing CLI/Tk controls remain unchanged.

1. Select Cancel Task, Cancel Operation or Safe re-admission (resume).
2. Enter the exact UUID (available in inspection), read owner target
   metadata and its exact version.
3. Preview the exact change. Owner validation remains pending; version
   match is not execution eligibility.
4. Explicitly confirm that action and revision. The application owner
   reauthenticates, checks current selection, exact approval digest,
   version, deadlines, eligibility and expiry, commits or rejects, and
   returns its existing receipt.
5. Refresh the exact receipt to see current owner state versus the
   original committed result. An interrupted submission is not success;
   only exact receipt lookup is available while it is unresolved.
   No automatic mutation retry. Explicit denial requires a new read and
   preview. Browser logout/navigation clears in-memory handles and views;
   it does not undo a committed action or prove an in-flight action stopped.

POST /api/v1/admin/execution/actions/target, /preview, /approve and
/receipt are fixed application-only routes using the existing app-host
transport and owner request contracts. No serialized actors, generic
owner dispatch or new authorization store. Expected versions are
canonical decimal strings converted to the existing strict integer
bounds before sending. The preview binding is domain-separated from
rename/lifecycle/configuration and covers browser nonce, request ID,
exact action, target, version and owner approval digest. Owner responses
are projected and validated; request and target IDs must match. Two
concurrent action calls per launcher, existing same-origin/Host/CSRF
boundary and owner fences, session recheck before publication. No browser
persistence. The app session is revalidated every five seconds while
the control view is visible. Approval/receipt state is in-memory only.

CANCEL_TASK changes the Task owner's state, not linked Operation stop.
CANCEL_OPERATION can return CANCELLED, CANCEL_REQUESTED or
OUTCOME_UNKNOWN; only the current recorded CANCELLED state is the
owner's stop confirmation, not independent evidence of physical stop.
A historical unknown receipt may later show a separately reconciled
current status. RESUME_OPERATION uses the existing F5c2 limited safe
re-admission path: selected Foreground, USER-origin FOREGROUND_ASYNC,
suspended PREPARED NONE/READ_ONLY generic work without pinned Task,
managed capability, input version, checkpoint or result, with remaining
attempt budget and valid deadline. The owner checks all requirements.
It does not reset attempts, create a new worker claim or grant execution.
Failed, RETRY_WAIT, unknown or owner-specific work cannot use a generic
retry. Existing automatic retry/recovery belongs to P0.

## Validation and rollback

```sh
pytest -q tests/test_admin_execution_action_contracts.py \
  tests/test_admin_execution_controls.py tests/test_admin_execution.py \
  tests/test_p35_f5c1_operational_admin.py \
  tests/test_p35_f5c2_retry_capability_policy.py \
  tests/test_phase4_autonomy.py tests/test_phase4_preparation.py \
  tests/test_phase0_operations.py tests/test_admin_http_integration.py
cd dashboard
npm test
npm run build
```

Local Node v22.16.0: all three new frontend helper tests passed.
Targeted strict TypeScript 5.8.3 check passed (NodeNext, ES2022,
allowImportingTsExtensions, local Node types). Verified exact Git blobs
`1d4cf5f28647f39485776a412a7cd7c197dbbcf4` (execution_actions.ts) and
`56dec27af8dc8fda33da3a3b0d45888e6a147761` (execution_actions.test.ts)
at `2940afffc5e1eaea5364d6ba83a7180b1171a785` (unchanged in later
commits). Full checkout DNS failed; Psycopg and React build dependencies
unavailable locally. Python contract/integration tests, full dashboard
build and manual browser/host checks pending. No actual provider calls
or production DB access. Existing owner tests retained; two existing
actual alignment/priority scenarios now additionally assert monitor
projections.

Rollback: no migration. Revert additive read/action adapters and
dashboard views; restart launcher deliberately. Do not delete durable
owner approvals, receipts, events or operation history. No new policy,
dependency, scheduler, model call, recovery behavior or authority.
Disposition: implementation candidate, acceptance BLOCKED pending
exact-head CI and browser/host validation. No independent gate closure.
Next ADM-5A.
