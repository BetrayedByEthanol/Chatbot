# P2-F3.4b — Individual feedback validation optimization

Base main: `af5bc11712195bc99a265b6f96de0785ff9bf3c5` (merged #162). Approved targeted performance follow-up; no new policy, owner authority, model route or phase-exit decision. **Candidate CI NOT RUN at authoring.**

## 1. Measured starting point

Both #162 [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46221639935) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46221639941) PASS. Reopened and inspected actual [same-database predicate report](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46221639935/artifacts/15294084223) and [fixed performance report](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46221639935/artifacts/15293954313).

| Matched direct-body metric | 0075 | 0076 |
|---|---:|---:|
| p50 ms (six pairs) | 786.943 | 210.656 |
| p95 ms | 803.662 | 215.735 |
| Planning ms (one EXPLAIN) | 512.232 | 83.217 |
| Execution ms (one EXPLAIN) | 276.975 | 99.467 |
| Shared buffer hits (one EXPLAIN) | 8,586 | 3,078 |

| Current fixed-gateway full path | Disabled p50 ms | Enabled p50 ms |
|---|---:|---:|
| Response | 37.875 | 1081.823 |
| Context | 25.691 | 696.614 |
| Delivery ACK | 20.708 | 395.751 |
| Ingress to ACK | 76.711 | 1497.867 |

Six matched pairs. Enabled response p95 1305.928 ms. Installed basis/usable/projection p50 (four samples each) 324.830/325.414/372.359 ms respectively. JIT-off again did not materially help. Direct-body and installed-function timings measure different execution boundaries. Prior F3.4 cross-run response p50 2900.480 ms enabled, 28.344 ms disabled; not a controlled same-run comparison.

0076 materially reduced the cost of combining the two deep feedback views. The remaining exact feedback view still combines admitted feedback, adjacency, delivered observation and attribution event in one expanded join graph. The deep join shape is the specific hypothesis tested here; the relative contribution of nested source eligibility checks is not yet isolated. F3.4a regression contracts passed, frozen provisional precision/recall unchanged, three of three eligible completed recovery horizons recovered. No improvement in real-model Cognitive proposal reliability (0/4 committed), independent labels and target-host acceptance remain open.

## 2. Narrow implementation

[Migration 0077](../migrations/0077_feedback_point_validation.sql) defines approach_feedback_point_current(uid,iid,fid), returning the same composite row type as current_relationship_approach_feedback. It is an exact point read for an already-attributed feedback record, not a new admission or learning API.

1. Materialize the exact scoped feedback record using its immutable primary key.
2. Materialize the exact response's current_delivered_approach_evidence row. This reuses the existing canonical view, including actual delivery, text digest, capture origin, raw and entity lineage, admitted original source and exclusion of broad lineage/speech.
3. Materialize the exact feedback turn's original adjacency/context query (admission, current reset generation, selection generation, delivered-at/observed-at ordering, source eligibility, no intervening delivered follow-up) against that delivered row.
4. Join the pinned feedback and context to the original trusted attribution event with all original event predicates and return identical columns.

The 0076 basis function now calls this point validator for both exact feedback IDs. The entire basis predicate tail remains byte-identical. Canonical views 0074/0075 and other admission/inspection callers remain unchanged. No general-purpose view rewrite or global planner configuration. Both functions retain default VOLATILE SQL behavior, no persistent cache, no data/schema changes other than function definitions, no result carried across inference or statements. Missing/null/foreign IDs return no rows. The new function is invoker security like the original SQL reads, not an authorization grant. Existing owner locks, source fences, current control, latest revision, correction, expiry and output gates remain unchanged.

This is deliberately a query-shape change, not removal of allegedly redundant source checks. The original delivery view still performs predictive, raw and entity checks; proving equivalence before removing any of those is separate work. There is a small duplication of the two canonical view query definitions in the point function: the static contract test detects divergence from their current migration definitions. Future changes to those views must review the point path in the same migration. No new retained copy or retention implication.

## 3. Verification and measurement

[Tests](../tests/test_p2f34b_feedback_point_validation.py) compare every returned column of the exact point result to the original view, verify the original 0076 body and installed basis agree, and exercise both support positions and original/feedback source loss, expiry/retraction, disabled learning, re-enable, reset, invalidated delivery, nonpresentation feedback and missing/null/cross-scope IDs. Static tests preserve both canonical query predicates (only sources substituted and exact pins added), the original comparison tail and statement-local boundaries. Existing 0075/0076 equivalence, F2 and F3 contracts remain required.

The opt-in profile compares six alternating pairs each of canonical feedback view versus direct point body, canonical view versus installed point function, and 0076 versus 0077 basis bodies, with identical inputs, unprepared statements, a repeatable-read read-only transaction, and complete row/Boolean equality. Separate EXPLAIN ANALYZE/BUFFERS/SETTINGS exports numeric plan counts and timings only. Warmups excluded, partial pair denominator explicit. Five lower-level probes measure delivered evidence, original and feedback predictive source checks, raw response lineage and entity response lineage; these overlap logically and cannot be summed as an execution decomposition. No timing threshold on shared CI runners.

CI runs this profile in a separate fresh disposable DB, archives p2-f34b-feedback-predicate for seven days, and reruns the existing F3.1–3, F3.4 and F3.4a workloads. The F3.4a profile still compares immutable 0075 and 0076 direct bodies; the installed-function equivalence assertion now exercises 0077. No raw text, SQL parameters, UUIDs or full plans in the new artifact.

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2feedback
export P2F34B_REPORT=artifacts/p2-f34b-feedback.json
python -m pytest -q tests/test_p2f34b_feedback_point_validation.py
```

Local PostgreSQL/psycopg not available; static source/diff verification only at authoring. No speedup claim. Retain the change only after equivalent results and measured benefit. If this reduces planning but not end-to-end cost, use the lower-level probes to decide whether additional source-level work is justified. Do not remove independent late rechecks, adopt new thresholds or expand this repair indefinitely. F3.5 consolidated review still requires measured residual risks, independent labels/fresh confirmation and real-model evidence; no phase or release acceptance by CI alone.
