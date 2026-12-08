# P3-F11.5 — Consolidated US-047 acceptance

8 December 2026. **Bounded technical acceptance reconciliation; proposed US-047 P → I (implemented core). Candidate integration CI/review pending. Not formal story/phase acceptance.**

## 1. Authority and scope

Reopened project source `persona_v2_5_1_reconciled_master_backlog.md` (22 November, 124 canonical IDs), PPA-US-047 (Confirmed, P0, Goal System), and Persistent Persona Agent Architecture v2.5.1 §§6.1, 6.4, 9.3, 21.1, 22.2. The two original acceptance criteria remain unchanged:

1. Bounded depth/breadth and dependency-cycle validation prevent runaway decomposition.
2. Decomposition stops when measurable actionable tasks exist or evidence/permissions are missing.

The architecture also requires useful lazy recursion, stable approved parent outcomes, defensible child contribution, dependencies, permissions, executor and evidence, bounded planning cost, and continued nonconflicting work. Evaluation windows are not mandatory hierarchy depths; preference is not exclusivity. Legacy US-5.2 verification candidates retain their source/proposal status. This review does not modify requirements, create a new planner or adopt proposed details.

## 2. Verified baseline

Main [`f31592b0d545869532a2c537b2bf9b4cbce378f5`](https://github.com/BetrayedByEthanol/Chatbot/commit/f31592b0d545869532a2c537b2bf9b4cbce378f5), merged #240, identical Git tree `68b96139acca867329e2e374858ac9ef8ae99480` to final tested head `242fce3b80c29c6509659ca9df0ed606d9133ba5`. Verified exact PR heads and workflow conclusions for all five increments; prior intermediate counts from their milestone records and latest exact job logs.

| Increment | PR / final tested head | Phase 0 PostgreSQL | Phase 1 |
|---|---|---|---|
| F11.1 existing planning context | [#236](https://github.com/BetrayedByEthanol/Chatbot/pull/236) `a2433793ff1eae23d7fdaf3ce38044e9c57ea228` | [48040841182](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48040841182): 3,834 passed | [48040841157](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48040841157): retry PASS |
| F11.2 revisioned planning facts | [#237](https://github.com/BetrayedByEthanol/Chatbot/pull/237) `eb85ca72ceec7b64fc353a341de6448f8b99e072` | [48059196116](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48059196116): 3,850 passed | [48059196084](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48059196084): retry PASS |
| F11.4a root workload | [#238](https://github.com/BetrayedByEthanol/Chatbot/pull/238) `98b8be3a883880475f7477f2758ea724283f7edd` | [48068545233](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48068545233): 3,870 passed | [48068545337](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48068545337): PASS |
| F11.3 local feasibility/maturity | [#239](https://github.com/BetrayedByEthanol/Chatbot/pull/239) `0d0749eb7ecf9962ac06ca20635b6a70cf32ae9a` | [48081630120](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48081630120): 3,907 passed | [48081630222](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48081630222): PASS |
| F11.4b recursive owner admission | [#240](https://github.com/BetrayedByEthanol/Chatbot/pull/240) `242fce3b80c29c6509659ca9df0ed606d9133ba5` | [48124118244](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48124118244), job 147682369795: **3,937 passed / 12 skipped / 1 warning** | [48124118175](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48124118175), job 147682369884: PASS |

Latest no-driver suite **1,628 passed / 591 skipped / 1 warning**, five base contracts passed separately. Original #240 head `0a65324` PostgreSQL passed 3,936; five no-driver collection errors fixed by lazy runtime imports plus fresh-process regression. Corrected head adds 23 pure cases and seven PostgreSQL cases versus #239. The 12 skips are optional NumPy/ONNX/ASR, seven opt-in P2 probes (six run separately and live affect in Phase 1), and two opt-in research probes; no F11 tests listed in skip summary. Six isolated Phase 2 probes passed. Phase 1 real qwen2.5:0.5b, four turns, JSONL transport, durable recovery, immediate/supervised deferred tool and exactly-once ACK passed; output-ready p95 1,907.70 ms, delivery p95 2,002.88 ms. These are generic live integration observations, not target-model planning quality or F11-specific latency measurements.

No independent rerun on merge SHA, local checkout/test execution, per-case JUnit reconciliation or independent model adjudication. Source code and test pointers below support the technical interpretation of the full-suite evidence.

## 3. Criterion disposition

B means bounded implemented core supported by merged owner-path regressions, not formal acceptance PASS.

| Original US-047 criterion | Assessment | Evidence |
|---|---|---|
| C1 — Bounded depth/breadth and dependency-cycle validation prevent runaway decomposition. | B (unchanged) | Existing hierarchy depth 5, breadth 12, DAG validation, 32-node plan snapshot, 128 Task / 24 run projection and 24 semantic item limits; F11.4b root inventory 16, recursive nodes 64, Task demand 128. Existing owner graph fences, explicit no-partial-total/over-limit abstention, bounded Background probes, one candidate per evaluation and no model under locks. [Goal planning](../src/persona_agent/goal_planning.py), [Goal relationships](../src/persona_agent/goal_relationships.py), [Task state](../src/persona_agent/task_state.py), [recursive workload](../src/persona_agent/goal_recursive_workload.py); [owner tests](../tests/test_goal_planning.py), [Goal DAG](../tests/test_goal_relationships.py), [Task owner](../tests/test_phase3_tasks.py), [workload contracts](../tests/test_goal_recursive_workload_contracts.py). Target-host cost remains G5. |
| C2 — Decomposition stops when measurable actionable tasks exist or evidence/permissions are missing. | B (advanced from P in supported owner paths) | F8.6 local/Background existing Task/Procedure work, prior coverage, lineage, prerequisites, source currentness; F8.9 exact Task-bound method inventory and abstention; F11.1 temporal/priority/strategy context; F11.2 exact separately approved pursuit/effort/availability; F11.3 distinct maturity, readiness and numeric feasibility, deferral short circuit and advisory veto; F11.4a/b distinct root and recursive Task workload scenarios, descendant work/review stop in legacy local admission, affected recorded pursuit/workload gates and exact reviewed-gap approval pins, inference-time revalidation and independent explicit planning. [F8.6](../tests/test_p3_f86_derived_admission.py), [F8.9](../tests/test_p3_f89_task_bound_procedure_context.py), [F11.1](../tests/test_p3_f111_planning_context.py), [F11.2](../tests/test_p3_f112_planning_inputs.py), [F11.3](../tests/test_p3_f113_contextual_feasibility.py), [F11.4a](../tests/test_p3_f114_cross_goal_workload.py), [F11.4b](../tests/test_p3_f114b_recursive_workload.py). No automatic execution, completion or commitment from advice. A separately approved, current complementary gap may still be reviewed rather than imposing a blanket sibling prohibition. |

### Why change classification now?

The last material central implementation gap cited for US-047 was structural-only planning and incomplete local sibling stopping: actual work could be bypassed by legacy derivation and shared user workload was only advisory. F11.4b now implements and tests scoped owner-side stops and exact approval renewal for those paths. The implementation matrix defines I as central behavior with associated coverage, not comprehensive verification. Recommend **P → I** for bounded US-047 technical core on merged evidence, with the classification update proposed on this branch and merge contingent on candidate CI/review. Independent model/behavior/target-host acceptance is explicitly not closed. No unrelated story promotion.

## 4. F8 residual reconciliation

| Gap | Disposition |
|---|---|
| G1 / G2 | Closed in covered paths by F8.6; strengthened by F11.4b descendant and exact-context gates. |
| G3a | Closed in covered shared/private/dual-bound run inventory paths by [F8.9](p3-f89-task-bound-procedure-context.md), verified #227 per F9.1. Unsupported context abstains rather than relying on Task text alone. |
| G3b | Open, chiefly US-058: same-Goal later obstacle can gate every revised linked method; exact affected-method evidence and independent B15 review needed. |
| G3c | Open broader method/semantic scope. Conservative abstention for unsupported composition, runtime choices, mismatched history and missing bindings; retained history can exhaust review budget, bounded probes can starve later candidates. No general method interpretation claim. |
| G4 | NOT RUN: independently adjudicated held-out target-model contribution, distinctness, measurability, feasibility, abstention, goal drift and dialogue quality. Synthetic model findings validate contracts, not correctness of judgments. |
| G5 | NOT RUN: representative large-inventory SQL/read/lock costs, context/token/LLM latency, Foreground contention and stale/cancel behavior on target host. Generic Phase 1 timing is not evidence for this workload. |

## 5. Consolidated executable acceptance candidate

[Two parameterized PostgreSQL cases](../tests/test_p3_f115_us047_acceptance.py) join existing owner commands and actual lifecycle/scheduler/worker paths rather than mock admission:

- Approved parent with a measurable child, an independent goal, explicit current strategy/pursuit, separate windowed Task estimates and shared availability. Deliver actual source/approval responses.
- Root Strategy estimate sum fits, recursive Task minimum exceeds budget. Positive synthetic expansion finding becomes clarification. Legacy sibling proposal is stopped; explicit structural gap cannot stage a P2 Goal evaluation in a real ready Background epoch.
- Return to Foreground; increase budget through approved revision. Structural snapshot remains unchanged, expansion digest changes; reject old digest even with separate approval. Record fresh exact reviewed gap.
- In the next ready epoch, stage and replay one evaluation, produce one complementary pending proposal through actual worker, not a Task. After Foreground return, unchanged context permits separately checked semantic adoption; a permissive budget revision supersedes the stale proposal before another model call.
- Preserve original parent criterion/status, independent Task readiness, no extra Tasks/implicit execution or achievement, and exact receipt replay.

New cases NOT RUN at authoring; Phase 0 candidate CI required. They supplement the verified F11.4b owner-gate/worker-race cases. No new runtime contract, schema, workflow or permission changes.

## 6. Boundaries and decision

Recorded effort/capacity is a bounded scenario, not measured remaining effort, disjoint work, resource scheduling or a promise of feasibility. General physical resources, overlap resolution, multiple availability windows, future recurrence workload, and automatic natural-language acquisition of planning facts are not implemented. Missing facts remain unknown; unrecorded commitment preserves the bounded legacy proposal path rather than silently granting new authority or imposing global denial. Explicit Task-window association is not a Task execution restriction; F11.3 local elapsed/deadline fit remains advisory rather than an independently enforced complete resource admission rule. Exact expansion pins cover the recorded facts in the implemented projection, not all external feasibility; direct externally inferred local proposals have current owner checks but no captured pre-inference pin unless routed through internal review/worker. Nested structural sufficiency is not a certificate of current workload admission. No universal planner or scheduler expansion is justified by this acceptance review.

**Disposition:** F11.5 technical reconciliation candidate complete; proposed **US-047 I** for bounded central behavior, subject to candidate CI/review. US-057 and US-058 remain P; US-057 implemented core recommended in supported ongoing count scope, recorded classification unchanged. No story/phase/priority/authority requirements modified and no formal acceptance checkbox promoted. Counts on this branch: confirmed Phase 3 **14 I / 2 P / 0 M**, proposed-only **0 I / 1 P / 3 M**, all Phase 3 **14 I / 3 P / 3 M**, canonical 124 **52 I / 57 P / 15 M**, confirmed/mixed 92 **49 I / 37 P / 6 M**. Before this PR merges, main remains 13 I / 3 P confirmed.

Next: validate this candidate; separately reconcile US-057 if authorized and review US-058 remaining material contribution/affected-method scope. Do not start a new design or generalized resource ledger. Independent G4/G5 and C07/device, A/B/Q01–Q08, applicable D/07B3/DEC-03, R1.4d.5a deferred and dependent 5b/R1.5 unsatisfied remain open. Formal Phase 2 exit BLOCKED and Phase 3 exit OPEN with unmet prerequisite; no Phase 4 formal exit or deployment approval.

## Candidate CI correction

Initial F11.5 head `0b6a56edc8be54bb615e3ddc8816c0325bc0c68d`, [Phase 0 run 48142244115](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48142244115), job 147746747651: 3,938 passed / 1 failed / 12 skipped / 1 warning. Both new integrated cases passed (8.84 s and 9.02 s); the sole failure was documentation consistency, because the roadmap phase count and MVP-06 primary crosswalk still reflected the previous classification. Updated those current tables and aggregate prose to match all 124 matrix rows; no test, runtime or authority changes. Independently checked every phase and primary crosswalk count against the candidate matrix using a static parser; corrected-head CI remains pending. Later Phase 0 steps were not reached and no Phase 1 run was reported on the initial candidate head.

## Final evidence reconciliation — F12.1 (8 December 2026)

Merged #241 `8f59902ff61b1d0682511c081edcfcd5b6b71e14`, identical tree to corrected tested head `e899220d2b4f3016f96278085c97709a9c97b7f7`. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48149161077), job 147771256843 SUCCESS: 3,939 passed / 12 skipped / 1 warning; no-driver 1,628 passed / 592 skipped / 1 warning. Both integrated cases accounted for in full-suite delta; no separate Phase 1 run for this test/docs PR. US-047 I merged; confirmed Phase 3 14 I / 2 P. [F12.1](p3-f121-us057-reconciliation.md) proposes US-057 P→I. Earlier candidate annotations historical; formal gates unchanged.
