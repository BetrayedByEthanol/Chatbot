# P3-F11.2 — Pursuit commitment, effort and resource facts (US-047)

8 December 2026. **Contract-first technical candidate, not US-047 or phase acceptance.**
Baseline merged [#236](https://github.com/BetrayedByEthanol/Chatbot/pull/236) `3210d6f0f8f84af5eb199a15b5b01d748b2c03f4`, exact tested head `a2433793ff1eae23d7fdaf3ce38044e9c57ea228`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48040841182) SUCCESS, 3,834 PostgreSQL passed / 12 skipped / 1 warning; no-driver 1,549 passed / 587 skipped / 1 warning. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48040841157) SUCCESS after retry. The initial F11.1 documentation-link failure was fixed; the subsequent longitudinal Ollama excessive-generation timeout passed on retry, not root-cause remediated.

## Authority and scope

v2.5.1 §§6.1, 6.4 and 21.1; canonical US-047 C1 bounded depth/breadth/DAG and C2 useful stopping when work is actionable or evidence/permissions are missing. C1 implemented core, C2 partial. F11.1 exposes temporal, priority, strategy and recursive context. F11.2 adds explicitly approved planning inputs, without changing Goal lifecycle, Task readiness, scheduling or execution authority. No automatic extraction, commitment inference, global priority score or optimization. This is a bounded implementation decision, not a change to the canonical story.

## Contracts and ownership

| Input | Meaning | Scope / unit |
|---|---|---|
| PURSUIT | UNKNOWN, EXPLORING, COMMITTED, DEFERRED; optional conditions and expiry | One approved Goal (root or child); not strategy selection, accepted workload or permission |
| TASK_EFFORT | Positive bounded min/max minutes, or explicit unknown | One existing unfinished Task, per occurrence and for its existing executor; not actual observed duration |
| STRATEGY_EFFORT | Positive bounded min/max USER minutes for a stated finite window, or unknown | Exact current selected strategy episode; total effort, not additive to implementing Tasks |
| AVAILABILITY | Available USER minutes and optional limitations in a finite window, or unknown | Shared across goals of selected User × Persona, net of outside commitments; zero is meaningful |

`PlanningWindow` requires explicit timezone, increasing elapsed instants, 1 minute to 90 days. Effort estimates are bounded 1..129600 minutes, availability 0..129600 minutes, with known window capacity checks. Ranges represent acknowledged estimates, not measured performance. Availability describes total available effort within the declared window, not a live reservation or automatically tracked remaining balance. Latest availability revision supersedes its predecessor even if its window is future or has expired; no multi-window ledger or implicit recurrence. Unknown/missing values are not zero, infeasibility or consent. These numerical bounds are conservative implementation budgets, not new user policy.

The Goal planning owner records planning facts; Task and Strategy owners retain authority over definitions, state, selection, evidence and readiness. Estimate admission pins the existing Task/Goal version; selected-strategy effort additionally pins the exact selection episode. A later Task priority change need not erase a historical estimate of its unchanged definition. No update to Goal or Task versions merely to record planning evidence. No inference of a parent's commitment as a child's commitment.

## Durable revision and projection

`SetPlanningInputCommand` extends the existing Goal authenticated-user approval challenge and receipt mechanism. Its discriminated payload binds all fields, subject and expected revision. `record_planning_input` checks selected Foreground generation, exact separate confirmation, both source turns in that generation, scoped owner identities, current version/selection, ongoing Goal/unfinished Task, expected latest revision and unexpired window. Uses existing Task graph fence and target owner row, then existing Goal event stream, receipt/outbox and late Memory fence. Current source/approval and relevant owner evidence are rechecked before commit. No model or tool under transaction locks. Idempotent exact replay, conflicting receipt/optimistic revision rejected; losing transaction leaves no new event.

Journal event `goal.planning.input.recorded.v1` stores typed value, scope, revision, previous event ID, original source and approval turn IDs, `dispatch_authorized=false`. Migration 0108 adds only a partial latest-head index; no new mutable table, service or scheduler. Latest event is authoritative for the recorded fact. Projected states UNRECORDED, UNKNOWN, CURRENT, FUTURE_WINDOW, EXPIRED, REASSESSMENT_REQUIRED distinguish absence, explicit clearing, validity and withdrawn evidence. Noncurrent values are not exposed as valid model facts; no older-value fallback. The selected-scope read API returns recorded fact currentness, not target eligibility; historical strategy episode estimates are not reused for new selections. Journal retention follows existing event/evidence policy.

`SemanticPlanContext.planning_inputs` captures exact recorded heads for assessed subtree/ancestors, their current strategy selections, considered Tasks and persona availability. Batched bounded reads under existing graph/Goal/Memory fences. No unrelated goal facts; no unbounded inventory or truncated positive context. Missing entries mean unknown. Same F11.1 context digest rechecked after inference, so revision/expiry/withdrawal changes discard outdated advice. No new automatic inference or execution grant. Durable coverage review remains separately approved and does not yet pin the new input digest.

## Tests

[No-driver contracts](../tests/test_planning_input_contracts.py): 8 cases (strict bounded effort, elapsed timezone capacity, unknown versus zero, unknown pursuit shape, nonauthoritative projection and exact approval hash).

[PostgreSQL regressions](../tests/test_p3_f112_planning_inputs.py): 8 cases (exact approval, replay/CAS/scope, zero/clear; separate Goal/Task/Strategy facts and recursive model context; revision and source withdrawal during inference; withdrawn approval rollback/expired admission; selection replacement; future/expiry without fallback; concurrent same-revision writers). Uses real owner commands, synthetic model results and a synthetic projection clock for deterministic window transitions. No independent semantic evaluation or actual workload measurement. Candidate not locally executed; CI required.

## Deferred decisions / limitations

F11.2 deliberately does not enforce DEFERRED or available time as new owner stops. It introduces evidence contracts for subsequent F11.3 contextual feasibility and maturity; F11.4 cross-goal aggregate workload, overlap/commitment and stopping semantics; F11.5 acceptance. No natural-language write/approval route for the new command yet; explicit trusted API only. No recurring schedule, multiple availability windows, auto-reservation, resource types beyond USER time and qualitative limitations, strategy/Task effort inference or aggregate arithmetic. Task execution-window inconsistency, legacy sibling admission, durable coverage digest pinning, F8 G3b/c/G4/G5 remain open. No automatic authority, completion or status change. US-047/058 remain Partial. US-057 implemented core recommended in supported ongoing count scope, recorded classification remains P pending explicit reconciliation. Phase 2 formal exit blocked (R1.4d.5a deferred, 5b/R1.5 unsatisfied); Phase 3 open. No deployment approval.
