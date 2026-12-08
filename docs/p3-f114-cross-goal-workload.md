# P3-F11.4 — Bounded cross-goal workload and advisory stopping

8 December 2026. **Technical candidate; separable F11.4 slice ahead of F11.3 by operator request.**
Baseline merged [#237](https://github.com/BetrayedByEthanol/Chatbot/pull/237) `a3d9b6df12c453eec73dd956e58a4e85f2bd415a`, exact candidate head `eb85ca72ceec7b64fc353a341de6448f8b99e072`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48059196116) SUCCESS, 3,850 PostgreSQL passed / 12 skipped / 1 warning; no-driver 1,557 passed / 588 skipped / 1 warning. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48059196084) SUCCESS after an HTTP 500 in live P2-F3.4; provider reliability remains unresolved. F11.2's initial test fixture was corrected to renew child contribution after a material strategy selection.

## Authority and scope

US-047 C1 bounded depth/breadth/DAG and C2 useful stopping when work is actionable or evidence/permissions are missing. Architecture v2.5.1 §§6.1, 6.4 and 21.1. F11.1 and F11.2 merged; F11.3 (local contextual feasibility and maturity) is not implemented. This increment compares explicitly recorded root strategy estimates against the shared persona USER time budget and constrains existing read-only semantic expansion advice. It is not complete cross-goal feasibility, remaining-capacity accounting or authoritative decomposition stopping.

## Comparison contract

Use the latest source-current AVAILABILITY fact (CURRENT or FUTURE_WINDOW) as a single explicit total-window budget. No arithmetic if absent, unknown, withdrawn or expired. Under the existing Task/relationship graph fence, inventory up to 16 ongoing independent roots, merge IDs into the existing sorted Goal lock union, verify inventory, then take the existing late Memory fence. Only current independently approved active roots with explicit unconditional COMMITTED pursuit covering the window and current selected Strategy evidence are candidates for numeric contribution. Only exact same start and end instants are comparable; no overlap prorating. Conditional pursuit, expiry before window end, missing/stale sources, unconfirmed pursuit or incomparable/missing estimates remain unresolved, not zero. Exploring/deferred and paused roots are not counted as current committed active root strategy estimates, which does not establish that they consumed no time. A limited inventory exposes no partial sum.

| Comparison | Meaning |
|---|---|
| SINGLE_MIN_EXCEEDS | An individual recorded minimum estimate exceeds the total budget. |
| ADDITIVE_MIN_EXCEEDS | Sum of known minimum estimates exceeds budget if counted independently. |
| ADDITIVE_MAX_EXCEEDS | Sum of known maximum estimates exceeds budget if counted independently. |
| INCOMPLETE | No known numeric overage, but some active root commitments/estimates are unresolved. |
| KNOWN_SUM_FITS | Known root strategy estimate sum is within the budget; not complete plan feasibility. |
| INVENTORY_LIMIT | More than 16 ongoing roots; no total returned. |

The minimum/maximum totals are scenarios, not actual measured usage or evidence that goals have disjoint work. Distinct goals can share effort. Never add child Strategy or Task estimates to these root Strategy totals; Task per-occurrence estimates and ordinary deadlines do not establish full-window membership. No assumed multiplication of recurring effort or summation of AGENT time into USER time. No inference of unused/remaining time or actual workload. No new resource allocation, overlap resolution, scheduler or priority score.

## Integration and stopping

`goal_workload.py` projects immutable typed evidence with root/version, commitment, selection, estimate and availability event pins. `goal_planning._prepare` only adds the root inventory when advisory workload is requested and availability has a recorded head. The existing default preparation path for other callers is unchanged. `goal_plan_advice` batches relevant pursuit and current selected-strategy facts; it retains F11.2's detailed local inputs and appends the bounded cross-root comparison to the semantic context and advice. No extra inference. Existing context size limits and post-inference digest revalidation catch changed external effort, source withdrawal, selection or inventory. No new database migration. No model/tool under locks.

`owner_recommendation` downgrades ADDITIONAL_BRANCH_NEEDED to NEEDS_CLARIFICATION when numeric contention, incomplete inventory/estimates or saturation leave no demonstrated headroom in this root-estimate scenario. This does not deny independently authorized existing work. SUFFICIENT_FOR_NOW for an assessed root with a counted USER estimate is downgraded on known numeric contention; independent coverage advice is retained. The model still must establish distinct contribution, measurability and owner coverage constraints. When known estimates fit with headroom, a complementary branch may remain a suggestion, not a capacity reservation or a commitment. The comparison is advisory; no change to Task/Goal status, dispatch authorization, existing explicit root priority semantics or owner structural approval gates.

## Regression candidate

[16 no-driver cases](../tests/test_goal_workload_contracts.py): sums and range boundaries, unknowns/limits, exact time instants, partial overlap, source/conditional/expiry/deferred/paused cases, selective advisory veto. [4 PostgreSQL cases](../tests/test_p3_f114_cross_goal_workload.py): two roots with combined estimated overage, existing Task estimate not double counted, complementary branch after revised budget; external competing estimate revision or source withdrawal during inference while local structural snapshot remains unchanged; bounded inventory abstention. Actual owner commands, synthetic model outputs, no workload measurement. Candidate not locally executed; CI required.

## Deferred / remaining

F11.3 remains open, not silently skipped as complete. F11.4 residual: complete task-level and recursive workload coverage across roots, exact Task window association, shared/overlapping work evidence, actual remaining effort and conditional commitments, and stopping in local and Background admission rather than just advice. Existing durable plan-review digest does not pin the new workload context. No positive claim of whole-plan feasibility from KNOWN_SUM_FITS. F11.5 consolidation must address these boundaries and prior F8 G3b/c/G4/G5. US-047/058 remain Partial. US-057 implemented core recommended in supported ongoing count scope, recorded P pending reconciliation. Phase 2 formal exit blocked (R1.4d.5a deferred, 5b/R1.5 unsatisfied); Phase 3 formal exit open. No deployment approval.
