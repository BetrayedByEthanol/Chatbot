# P3-F11.4b — Recursive workload and authoritative stopping

8 December 2026. **Technical implementation candidate; CI and review pending. F11.5 consolidated US-047 acceptance explicitly PENDING.**

Baseline merged [#239](https://github.com/BetrayedByEthanol/Chatbot/pull/239) `d86ec552fe0dfb6a19595fe88be151ce7f7975e7`, exact tested head `0d0749eb7ecf9962ac06ca20635b6a70cf32ae9a`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48081630120) 3,907 PostgreSQL passed / 12 skipped / 1 warning; no-driver 1,605 passed / 590 skipped / 1 warning. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48081630222) PASS. Prior F11.4a root Strategy scenario and F11.3 local feasibility are retained.

## Contract and scope

US-047 C1/C2: bounded recursive decomposition and useful stopping with existing actionable work, insufficient evidence or permissions. Architecture v2.5.1 §§6.1, 6.4 and 21.1. This increment is a Goal-owner planning admission rule, not a new task scheduler, capacity reservation, automatic Goal retirement or execution permission.

- Optional, separately approved TaskEffortInput.window associates a full per-occurrence estimate with one explicit observation/planning interval. Legacy absent-window serialization and approval shape are preserved. Ordinary deadlines are not inferred workload membership; recurring Task slot instants are exact owner evidence. Explicit windows must fit the estimate and agree with any immutable recurring slot. Only wholly contained windows contribute; partial overlap is unresolved, disjoint windows excluded. No proration or invented future recurring slots.
- Scoped ongoing root inventory (maximum 16), recursive inventory (maximum 64 Goal nodes) and existing Task projections (maximum 128 Tasks) reuse one sorted Goal lock union and existing graph/late Memory fences. Over-limit inventory exposes no partial totals. Active aligned descendants and source-current roots with explicit unconditional full-window pursuit are considered. Distinct approved unfinished USER Task occurrences count once. Completed/cancelled/AGENT work is excluded; stale estimates, changed Task version, unresolved evidence or missing windows are not known minutes. Unfinished standalone Procedure work is unresolved, not a second Task estimate. No positive child pursuit inferred from root commitment.
- Recursive Task estimate totals and existing root Strategy estimate totals remain separate scenarios, never summed together. Their sums assume independent effort, not proven absence of overlap. Unknown demand is not free capacity. Known fit is not real-world feasibility, remaining effort or authorization.

## Authoritative stopping

The existing legacy admission guard now uses its bounded descendant inventory even without recorded availability. Existing active nonretired descendant Task/Procedure work, pending proposals or prior coverage reviews require the normal coverage-review path; empty branches alone do not impose a blanket sibling prohibition. Existing explicit user-approved planning remains independent.

For derived expansion, a recorded deferred/exploring/conditional/unknown/expired/stale pursuit on the affected lineage requires clarification. A committed root with recorded availability uses the same workload projections as planning advice: known aggregate pressure, saturation or limited inventory requires clarification; unresolved Task demand without an adequate existing root estimate scenario requires review. Known pressure in another committed root can constrain new USER workload under the shared budget. Unrecorded pursuit does not grant consent; legacy bounded planning remains available for compatibility without applying a global capacity prohibition to independent work. The separate recurring occurrence planner, explicit user-approved Tasks and existing execution eligibility are unchanged.

The read-only advice context includes the separate recursive workload and stable evidence digest. The owner downgrades unsupported positive findings on recorded pressure. One inference at most, with the existing post-inference context recheck. No model/tool call under DB locks.

## Exact context pins

For ADDITIONAL_BRANCH_NEEDED, GoalPlanView exposes the current optional expansion_context_sha256. ReviewGoalPlanCommand binds the exact digest to the user's separate approval; the existing immutable goal.plan.reviewed.v1 event retains the pin, with unchanged legacy payload when absent. The structural coverage snapshot remains separate. A structural gap can be recorded even when the owner cannot currently admit expansion. Latest gap admission requires both current structural review and exact current expansion context; changed facts require explicit renewal, not fallback to an old review. Sufficient structural coverage is not a capacity claim.

The common legacy and reviewed-gap gates run before admission and at late validation. Background worker legacy preview carries the exact context pin to both atomic candidate and abstention finalizers; the just-inserted candidate is excluded only from its own final inventory. Pending legacy semantic review compares its preview pin again after inference. The direct trusted local entry points without internal inference retain current owner checks before/after their own writes. No permission grants, lifecycle/Task status changes, extra persistence owner or SQL migration.

## Candidate regression coverage

- [Pure contracts](../tests/test_goal_recursive_workload_contracts.py): 22 cases, explicit membership/legacy serialization, recurring slot matching, stale/partial/unknown evidence, USER versus AGENT/completed work, scenario ranges/zero/saturation, unique identities and limited inventory.
- [PostgreSQL owner regressions](../tests/test_p3_f114b_recursive_workload.py): seven cases, real user approvals and separate Strategy/Task totals, reviewed-gap denial and exact renewal, descendant work and independent explicit planning, scoped pursuit deferral, permissive semantic context revision, Background exact-context candidate and rollover in candidate/abstention finalization.

Model outputs and clock changes in fixtures are synthetic. No local repository checkout or executed pre-fix reproduction. Candidate tests have not executed locally; CI required.

## Deferred / acceptance

F11.5 — Consolidated US-047 acceptance **PENDING by operator request**. US-047/058 remain Partial. US-057 implemented core recommended in supported ongoing count scope, recorded P pending reconciliation. Confirmed Phase 3 13 I / 3 P / 0 M; proposed-only 0 I / 1 P / 3 M; canonical 124: 51 I / 58 P / 15 M; no classification changes.

No general remaining-effort or actual capacity ledger, future occurrence multiplication, physical-resource or overlap adjudication, natural-language constraint acquisition or independent target-model semantic validation. Representative large-inventory lock/query cost must be measured; current Task projection omits historical/unscheduled future recurring work. Direct local external inference has no separate captured pre-inference pin unless routed through the existing internal review/worker path. Nested structural review state is not a certificate of current workload admission. No deployment approval, new architecture amendment or formal phase exit. F8 independent G3b/c/G4/G5 and C07/device evidence remain open; Phase 2 formal exit BLOCKED (R1.4d.5a deferred, 5b/R1.5 unsatisfied); Phase 3 formal exit OPEN.

## CI correction (8 December 2026)

Original candidate head `0a653244e570da12c5984dda62a3d29d39f12dde`: [Phase 0 run 48112107843](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48112107843) compiled successfully, PostgreSQL suite **3,936 passed / 12 skipped / 1 warning**, all calibration steps passed. The final no-driver collection failed in five modules: the recursive workload module imported the database-backed runtime exception at module scope. [Phase 1 run 48112107867](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48112107867) passed. P1 review correction: defer the same VersionConflict import to the five owner-backed functions; add a fresh-process regression that blocks Psycopg and imports the workload/semantic contracts and generates their schemas. No owner policy or CI gate changed. Corrected-head validation pending. F11.5 remains PENDING.

## Final evidence reconciliation — F11.5 (8 December 2026)

Merged #240 main `f31592b0d545869532a2c537b2bf9b4cbce378f5`, same tree as corrected head `242fce3b80c29c6509659ca9df0ed606d9133ba5`. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48124118244) PASS: 3,937 PostgreSQL passed / 12 skipped / 1 warning; 1,628 no-driver passed / 591 skipped / 1 warning. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48124118175) PASS. F11.4b verified; 23 pure cases (including no-driver import regression), seven PostgreSQL cases. Earlier pending annotations are historical. [F11.5 consolidated US-047 acceptance](p3-f115-us047-acceptance.md) now authorized; proposes US-047 implemented core, candidate CI/review pending; independent acceptance unchanged.
