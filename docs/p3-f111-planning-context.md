# P3-F11.1 — Existing Goal/Task planning context (US-047)

8 December 2026. **Technical candidate; no formal story or phase acceptance.**
Baseline merged #235 main `e47346e5499be5b5c8f424fda8562e36ccc65a2c`, tested head `82e9365fe9fed34efdd9d9904ffaf1e978bfd767`. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48005725977) SUCCESS, job 147271351384: 3,829 PostgreSQL passed / 12 skipped / 1 warning; no-driver 1,549 passed / 586 skipped / 1 warning. Phase 1 not reported for this head; #234's Phase 1 success is historical baseline evidence only. Both F10.4 cases added to the passing suite. US-057 implemented core recommended on the supported ongoing USER count scope; no independent metric or finite recurrence support. No independent execution of #235.

## Scope and implementation

US-047 C1 bounded depth/breadth/DAG already implemented core; C2 useful stopping remains partial. v2.5.1 §§6.1, 6.4, 21.1 distinguish goal outcomes, strategies, tasks, time windows and priority. A contributing sibling is not invalid because another branch has actionable work. Goal approval, pursuit commitment, priority, feasibility and readiness are orthogonal. F11.1 exposes **existing** owner facts before introducing new constraints; no blanket sibling ban, global rank, new persistence schema, user resource inference or authorization change.

| Existing owner fact | F11.1 projection |
|---|---|
| Goal horizon, target and evaluation bounds | GoalView and typed SemanticGoalContext for the active assessed subtree and actual ancestors; null means unspecified locally, not inherited absence. |
| Selected strategy | Exact latest selection and strategy IDs, approach and currentness via Strategy owner's existing _selection_current; stale selection abstains, no fallback. |
| Task deadlines and priorities | Typed SemanticTaskConstraints from existing TaskView; preference is nonexclusive, RUN_AFTER and prerequisites are separate. Existing suspension/exclusive-other blockers retained. |
| Recurring slots | TaskRecurringWindow uses existing UTC date fallback or explicit pinned Berlin instants; exposed in TaskView and semantic input. Ordinary Task snapshot serialization retains old shape when absent; old recurring coverage may need reassessment because it lacked the now-exposed facts. |
| Root Goal arbitration | Existing owner projection for open pairs involving the assessed root plus relevant resolved non-resource conflict heads; competing outcome and criterion; unrelated pairs omitted. No global numeric score. |
| Recursive inventory | Existing F8 bounded active/current contribution branches, actual tasks and methods retained. Include ancestor metadata when assessing a child. No new auto-decomposition path. |

`goal_planning._prepare` optionally collects arbitration rows under the existing Task/relationship graph fence, adds endpoints to the **same sorted Goal lock union**, then takes the existing Memory fence. `goal_arbitration._project_rows` receives those locked rows, not a second unsorted lock acquisition. The default preparation path for all other callers is unchanged. Advisory context and selected strategies are assembled under the existing owner fences; inference remains outside transactions and the existing post-inference context hash comparison catches changed priority or withdrawn strategy sources. Existing context budgets remain; no silent truncation for positive advice. Owner recommendations remain advisory and independently approved plan reviews continue to use their existing snapshot contract.

## Regression candidate

[Five PostgreSQL cases](../tests/test_p3_f111_planning_context.py): real Goal/Task and arbitration owner commands and source withdrawal; deterministic synthetic model findings.

- GoalView dates; root/child and child-only inherited context; selected strategy and Task deadline, PREFER_OVER, RUN_AFTER with dependency readiness.
- Relevant root preference included, unrelated pair omitted; preference revision during inference invalidates advice without creating plan review.
- Strategy proposal-source withdrawal during inference discards advice; subsequent stale strategy stops before inference, no fallback.
- Existing UTC and Europe/Berlin recurring slots provide exact Task and semantic evaluation instants.

No local checkout/DB available; candidate not locally executed. Required CI before promotion.

## Boundaries and next increments

F11.1 does not resolve ordinary Task inherited Goal time-window enforcement; reproduce before modifying existing Foreground vs Background policy. It exposes current context to read-only advice; the additional context digest is checked across inference, not a new durable approval pin. Root priority projection is limited to existing independent root arbitration; no sibling-level preference or resource allocation is inferred. The legacy local sibling admission and owner structural stopping rules are unchanged. No general Task start/end window, duration/effort estimate, pursuit commitment, user availability/capacity or automated workload optimization.

F11.2: bounded pursuit commitment, effort estimates and evidence-backed planning constraints; identify appropriate domain ownership and unknown values. F11.3: contextual feasibility and maturity, preserve complementary branches and independent work. F11.4: cross-goal workloads and planning horizon/stopping regression. F11.5: consolidated US-047 acceptance. G3b/c and independent G4/G5 remain open; US-047/058 remain Partial. No deployment approval or phase exit. Phase 2 formal exit blocked (R1.4d.5a deferred, 5b/R1.5 unsatisfied); Phase 3 open.
