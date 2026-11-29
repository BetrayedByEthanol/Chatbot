# P2-F3.4a — Suitability validation performance repair

Baseline main `95e59ce2f82b7ef976a8a3ad617cf6a3336e4a0f` (merged #161). This is an approved focused repair of the measured F3.4 overhead, not a change to PRED-06/10 policy or Phase 2 acceptance. Architecture v2.5.1, owner/revision/source/control/delivery contracts and all existing story statuses remain unchanged. Candidate CI NOT RUN at authoring.

## 1. Verified bottleneck

Both #161 [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46216686008) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46216686055) passed. Downloaded and parsed the actual [fixed](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46216686008/artifacts/15292138011) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46216686055/artifacts/15292221575) reports. Six fixed pairs, four live pairs, PostgreSQL 16.16, JIT on, geqo_threshold 12, 4 logical CPUs on each runner.

| Fixed-gateway metric (ms) | Disabled p50 / p95 | Enabled p50 / p95 |
|---|---:|---:|
| Response | 28.344 / 34.625 | 2900.480 / 3812.323 |
| Paired response delta | — | 2872.167 / 3784.130 |

| Predicate (four samples per condition) | Default p50 ms | JIT-off p50 ms |
|---|---:|---:|
| Suitability basis | 1191.769 | 1193.711 |
| Usable | 1201.500 | 1204.835 |
| Projection current | 1253.215 | 1242.956 |

Basis outer EXPLAIN: 32,061 shared-buffer hits, zero reads, execution 1198.979 ms. The outer plan obscures nested SQL planning and execution. One measured enabled response had 764.208 ms in the usable query, 1558.717 ms across two projection-current calls, 40.534 ms across two predictive-fence calls, 26.127 ms in other client SQL. Delivery repeated projection-current for 783.325 ms. This localizes the cost to the evidence validation path rather than model inference or JIT, but does not establish the exact inner operator or its planning/runtime split.

The live model qwen2.5:0.5b produced enabled/disabled response p50 3448.449/1404.774 ms. Three overlapping HTTP pairs, unequal generated token counts, four rejected Cognitive attempts versus six successful fixed Cognitive operations. F3.4a does not repair model-output reliability or infer a contention improvement.

## 2. Repair

[Original 0075](../migrations/0075_approach_suitability.sql) joins two copies of current_relationship_approach_feedback in one query. Each expands current_approach_feedback_context and current_delivered_approach_evidence (multiple joins, source predicates and anti-joins). Joining both expanded views creates a large optimizer search space and potentially repeated eligibility work. Exact evidence cardinality is already bounded by the scoped revision and the two immutable feedback IDs.

[Migration 0076](../migrations/0076_suitability_basis_point_validation.sql) replaces only approach_suitability_basis_current(uid,iid,rid), retaining its signature and default VOLATILE SQL behavior:

1. Materialize the exact scoped revision (at most one row).
2. Independently materialize the current feedback view filtered by the pinned newest and second feedback IDs and scope (at most one row each).
3. Join those two results to the same original turn, observation and event rows; evaluate the original comparison predicates verbatim.

The optimizer can no longer flatten both deep views into a single giant join. No new index, table, column, stored evidence copy, cache, memoized eligibility, security-definer function or global setting. No function volatility relaxation. No migration to stored data; old migration is not edited. Each function invocation reads current evidence, and statement-local results are never reused across inference or output transactions. Null/missing/wrong-scope pins fail closed. As with 0075, wall-clock expiry is evaluated when the predicate runs.

**Preserved:** current authenticated input and delivery evidence, adjacency, actual text digest, exact source/event and owner revisions, same-generation learning, source eligibility, method/target/polarity, two independent conversations and outputs, expiry, explicit preference/correction and latest-version checks. The unchanged callers continue to acquire existing owner/Memory/Governance locks and perform late rechecks at preparation, commit, ACK, replay and speech/output. Nothing is removed from projection_current, usable, response_lineage_current, or predictive fences. No locks across model calls. Any further cross-call deduplication requires separate proof and is not part of this repair.

## 3. Verification

[New tests](../tests/test_p2f34a_suitability_point_validation.py) execute the original 0075 body directly as a test-only reference, compare it with the installed function in the same statement, and assert expected scope/control/reset behavior. Test both original source and feedback source, both newest and second pins, retraction/expiry, null choice, missing revision, cross-user and cross-persona IDs, disable/re-enable/reset, and rejected stale delivery. Existing F2.3–F2.6 contracts continue to cover correction, contrary revision, explicit preferences, actual delivery, replay, rollback, output fencing, speech and independent owner updates. A static regression checks the entire predicate tail is byte-identical to 0075.

The same-database diagnostic runs six AB/BA pairs of the exact old and new SQL bodies with identical bound UUIDs, default configuration, fresh unprepared statements, a repeatable-read read-only transaction and a statement timeout. Warmups excluded. EXPLAIN ANALYZE BUFFERS SETTINGS exposes top-level planning, execution and shared-buffer metrics plus counts of operator types, not raw plan text or source values. This isolates query shape under a matched workload; direct-body timings are not the same as cached function invocation or end-to-end response latency. Do not equate any plan structure with a measured cause before inspecting results. No timing assertion on shared CI runners.

CI also reruns the unchanged F3.4 fixed/live workloads, F3.1 calibration, F3.2 relevance and F3.3 recovery. Inspect both same-database comparisons and full response/ACK distributions against #161. Cross-run runner conditions are not paired. Verify all result/contract flags and denominators before concluding the repair is effective. If the remaining single-view expansion is still expensive, profile that narrower boundary before choosing a further change.

Run on a freshly created empty disposable PostgreSQL database:

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2suitability
export P2F34A_REPORT=artifacts/p2-f34a-predicate.json
python -m pytest -q tests/test_p2f34a_suitability_point_validation.py
```

The existing contracts workflow runs the opt-in profile separately on a fresh DB and archives p2-f34a-suitability-predicate; the unchanged F3.4 artifacts provide full-path comparisons. Live workflow path filters include 0076 and the new tests. The standard test suite skips only the opt-in profiler. No new accepted thresholds, real-user policy, provider selection, persistent logging or retention requirements.

## 4. Decision and remaining gates

The materialization boundary is a provisional implementation choice based on the observed predicate cost and join structure; its performance effect requires execution. No new timing guarantee. Retain the change only with equivalent evidence results and demonstrated benefit; keep old migration immutable and use a later corrective migration if needed. No target-host inference or general behavioral acceptance. Independent held-out labels, fresh unseen confirmation, real-model Cognitive proposal reliability, performance criteria and original Phase 0–2/Q gate review remain outstanding. F3.5 follows verification, not automatic phase exit.
