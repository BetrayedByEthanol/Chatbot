# P3-F11.3 — Contextual feasibility and planning maturity

8 December 2026. **Bounded technical candidate; not formal US-047 acceptance.**
Baseline merged [#238](https://github.com/BetrayedByEthanol/Chatbot/pull/238) `23791f3520f9381913ca4bbc39b19bff3d46a4b8`, exact tested head `98b8be3a883880475f7477f2758ea724283f7edd`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48068545233) SUCCESS, 3,870 PostgreSQL passed / 12 skipped / 1 warning; no-driver 1,573 passed / 589 skipped / 1 warning. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48068545337) SUCCESS. F11.4a root workload and advisory stopping merged before F11.3; task-level recursive workload/authoritative stopping remains F11.4b.

## Requirements and implementation boundary

Architecture v2.5.1 §§6.1, 6.4, 21.1; canonical US-047 C1 bounded depth/breadth/DAG and C2 useful stopping when work is actionable or evidence/permissions are missing. C1 implemented core, C2 Partial. Goal validity, current pursuit, lifecycle, authorization, structural maturity, semantic measurability, priority, owner Task readiness and practical feasibility must not be collapsed into one status.

`goal_local_feasibility.py` adds pure, bounded projections from F11.1/F11.2 owner facts. No migration, new owner store, model-output schema change, actual-resource ledger or additional inference. No changes to Task eligibility, Goal lifecycle, explicit approvals, existing priority policies, durable plan reviews, legacy/background admission or procedure execution. Existing F11.4a root estimates remain independent of local Task checks.

| Dimension | Projection |
|---|---|
| Structural maturity | OBJECTIVE_ONLY, BRANCHES_DEFINED, LOCAL_WORK_DEFINED; count defined active/nonretired branches separately from source-current aligned contributions. Existing owner next_review/reviewable is independent. Maturity exposed even on owner stop or insufficient context. |
| Pursuit | UNRECORDED, UNKNOWN, EXPLORING, COMMITTED, DEFERRED, CONDITIONAL, EXPIRED, REASSESSMENT_REQUIRED. Exact event pins; positive commitment is not inherited. Free-text conditions are not resolved. |
| Task readiness | ACTIONABLE, WAITING_PREREQUISITE, BLOCKED, EFFECTIVELY_COMPLETE derived from existing owner facts. Not mutated by estimated effort. |
| Numeric temporal fit | Compare one full per-occurrence estimate against the prospective elapsed planning bound. Min exceeds, range exceeds, within bound, unknown or not applicable. |
| Numeric availability fit | Compare full USER estimate only when the whole prospective bounded interval lies inside an explicit available-time window. Known zero differs from unknown. AGENT effort is not user time. |
| Measurability | Model-reported per-item evidence summarized as UNASSESSED, NO_ITEMS, ALL_ITEMS_MEASURABLE or REVIEW_REQUIRED. Not proof of parent success criterion or of independent real-world measurement. |

## Temporal and epistemic semantics

Take latest explicit ancestor/Goal evaluation starts and recurring start; earliest explicit ancestor/Goal target/end, Task deadline and recurring end. Evaluate prospective interval from max(current time, explicit start) to earliest end using UTC elapsed time, not local-clock subtraction. Goal evaluation bounds are planning horizons for this advisory comparison, not new Task execution restrictions. Future intervals are distinguished from contradictions or closed bounds. No comparable end means elapsed fit UNKNOWN; no contained availability window means budget fit UNKNOWN. A positive estimate is compared as if still fully required; actual partial progress, remaining effort, scheduling, prerequisite duration and real-world capacity are not measured. No proration, inferred work window, repeated-occurrence multiplication, aggregation or automatic time reservation. Completed work is not charged prospectively. Availability withdrawal/expiry remains unknown rather than zero, and does not invalidate structural advice by itself.

An unrecorded commitment or missing effort/budget is unknown, not consent or zero cost. For backward-compatible structural review, absence alone does not impose a new blanket stopping rule. `GoalPlanAdvice.practical_feasibility_established` is always false, even when both known numeric comparisons fit and model item findings are positive. Exact typed Task estimate and availability event pins expose recorded uncertainty and the applicable bounds. Strategy root estimate comparison remains in F11.4a; no double counting of Task and Strategy estimates.

## Review and inference behavior

The existing owner snapshot still controls reviewability; no local projection can bypass an owner stop. `GoalPlanAdvice.maturity` is derived from that exact snapshot, not persisted as a separate status. Where the existing context can be assembled, local assessment distinguishes:

- DEFER_PURSUIT: explicit deferral of assessed Goal or ancestor. Return CONTEXTUAL_STOP, no model call, no pressure to renew. Existing NEEDS_CLARIFICATION result is retained for compatibility; the separate disposition identifies defer rather than asking the user to justify it.
- CLARIFY_PURSUIT: explicit exploring/unknown/conditional/expired/stale pursuit on the assessed lineage or relevant unfinished Task/Procedure lineage. No positive coverage or expansion advice based on those facts. Independent work outside that scope is not suspended.
- REVIEW_RECORDED_EVIDENCE: withdrawn/expired Task estimate for unfinished work.
- REVIEW_TIME_FIT: contradictory/closed planning bounds or a full estimate exceeding known numeric bounds. No actual infeasibility or invalid objective is inferred.
- REVIEW_DEFINED_WORK / CLARIFY_OR_DECOMPOSE: no deterministic local conflict found; semantic contribution and measurability review still needed, not authorization or feasibility certification.

The deterministic local assessment enters the existing semantic context and returned advice. Owner recommendation downgrades unsupported positive findings to NEEDS_CLARIFICATION; actual scoped deferral short-circuits model inference. Legacy read-only structural coverage remains possible when resource facts are not recorded, without any positive practical feasibility claim. The existing F11.4a contention and additional-branch gates still apply.

`goal_plan_advice._read` captures a single planning evaluation instant for snapshot, local planning-input projection and workload projection under existing graph/Goal/Memory fences. Inference remains outside locks. Only stable explicit dates and categorical time-fit facts enter context digest (no ticking clock/remaining-time value). Re-evaluation detects a changed category or expired pursuit during inference even when structural snapshot hash is unchanged. No durable approval digest pin or authorization changes.

## Regression candidate

[32 no-driver cases](../tests/test_goal_local_feasibility_contracts.py): definition/currentness separation; seven pursuit states; range and zero-capacity comparisons; unknown budget/estimate, partial interval, unbounded, independent AGENT, completed or dependency-waiting work; inherited/recurring bounds; ancestor deferral; local owner veto; empty objective; contradictory bounds and withdrawn estimate/availability. [5 PostgreSQL cases](../tests/test_p3_f113_contextual_feasibility.py): real approved Task/Goal and planning evidence, overage with unchanged Task readiness and revised budget, model measurability separate from maturity, ancestor deferral with independent work preserved, owner stop on unreviewed branch, elapsed-threshold/pursuit-expiry races with synthetic clock. Model outputs synthetic. No local checkout or DB; candidate not locally executed, CI required.

## Deferred / continuation

F11.4b: task-level and recursive cross-goal workloads; explicit Task window membership where ordinary deadlines/evaluation horizons are insufficient; overlapping/shared work and remaining effort; authoritative Foreground/Background decomposition admission and exact durable review pins; no blanket sibling ban. F11.3 does not resolve full physical-resource constraints, real-world feasibility, natural-language input acquisition or independent semantic model-quality evidence. Existing independent F8 G3b/c/G4/G5 and C07/device evidence remain open. F11.5 consolidated US-047 acceptance after F11.4b; US-047/058 remain Partial. US-057 implemented core recommended in supported ongoing count scope, recorded classification remains P pending explicit reconciliation. Phase 2 formal exit blocked (R1.4d.5a deferred, 5b/R1.5 unsatisfied); Phase 3 formal exit open. No deployment approval.
