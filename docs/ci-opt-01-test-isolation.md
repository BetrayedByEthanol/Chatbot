# CI-OPT-01 — Test isolation and parallel regression execution

**Status:** implementation candidate; PostgreSQL CI and equivalent-run performance acceptance outstanding.
**Pinned base:** main 866f406a7b549d48fa9ffaa6006b408e7f19b36b (merged PR #301).
**Authority:** approved bounded CI infrastructure package only; no change to Persona architecture, ADM requirements, or Phase 3.5 exit criteria.

## 1. Measured baseline

The read-only audit inspected final-head Phase 0 jobs for PRs #282–301. Mean job duration 2,892.6 s (48m13s); main PostgreSQL-enabled pytest suite 2,765.9 s (46m06s; 95.6%). The 20 runs passed, with material runner variability (38m09s to 63m02s). The audit identified the global outbox drain in the Phase 4 Memory conflict scenario (mean 247.4 s call) and the Phase 0 command/event setup (mean 156.1 s, including unrelated shared-state processing). Initial migration time was not established by that setup measurement.

PR #301 [Phase 0 run](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49345971401) and [JUnit artifact](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49345971401/artifacts/16791649001): 4,511 passed, 16 skipped, 4,527 recorded cases, 293 files; summed recorded case durations 2,779.515 s. Historical evidence is not an exact-candidate performance comparison.

## 2. Bounded changes

- [phase0.yml](../.github/workflows/phase0.yml): two whole-file shards on independent GitHub-hosted runners and independent disposable PostgreSQL 16 service containers. Each runner executes the normal ordered SQL migration fixture and the real tests. No shared server, schema, lease, outbox, or resource pool across shards.
- [ci_shard.py](../scripts/ci_shard.py): each shard collects the full suite, then deterministically chooses whole files by historical duration hints (largest 30 modules, rounded) and item-count estimates for every other/new file. Collection order within each shard is preserved. These hints affect scheduling only, never eligibility.
- [conftest.py](../tests/conftest.py): opt-in fresh per-test database for the four Phase 0 command/event acceptance tests and the specific Phase 4 Memory conflict preparation test. Use the existing guarded randomized E2E database creation/drop helpers, apply every migration, and clean up only the created database. Retain the real earlier event, subscription, outbox drain, operation, Memory conflict and Background readiness assertions. No direct candidate insertion or production shortcut. Parallel CI's disposable service has CREATEDB. Ordinary local and serial-comparator tests keep the original shared-fixture behavior.
- All existing GUI smoke, separate calibration/benchmark, artifact and driver-free checks remain required in a separate acceptance-evidence job; their original commands and settings are unchanged. The live Phase 1 job is unchanged except its path filter now includes the shared fixture and Phase 0 workflow, so this infrastructure PR exercises the live gate.
- The original required job name postgres-contracts is retained as a final aggregate gate. It runs after both shards and acceptance-evidence and rejects failed, skipped or cancelled dependencies. It verifies both complete collections, exact assigned and finished node IDs, no duplicate execution, same checkout SHA/run ID, JUnit counts and identities, and matching collection skips. The latter are included once, not counted as executed tests. No successful aggregate report if coverage cannot be reconciled.
- The original postgres-contracts-report artifact retains postgres-contracts.xml and local-admin-gui-smoke.xml, plus ci-coverage.json. Per-shard raw manifests and JUnit reports remain available even if a shard fails. Combined JUnit suite time sums shard suite times, not wall-clock elapsed time.

## 3. Validation

[Driver-free sharding tests](../tests/test_ci_shard.py) cover deterministic file assignment, new-file inclusion, serial/parallel identity equality, a real pytest parameterized test, test and collection skips, and denial for missing/duplicate executions, divergent inventory, nonzero exit, wrong SHA and altered/missing JUnit cases. Nine tests passed locally using exact source blob hashes bc40ddbcfb11fc8cb210e07c39c352231627140c (sharding script) and a70d333d7f38555152f77d5fa55f7448a5b461c7 (test source). The local pytest version is not a substitute for CI's installed version.

A local read-only simulation reconstructed node IDs from PR #301's actual JUnit artifact, assigned all 4,527 cases across 146 and 147 files (2,441 and 2,086 cases), reconciled synthetic manifests and split XML using the exact candidate script, and verified a combined 4,527-case report. Historical summed case loads: 1,364.27 s (22m44s) and 1,415.25 s (23m35s). This proves neither database isolation at runtime nor actual parallel speedup. Local PostgreSQL/Psycopg and GitHub network resolution are unavailable; full database and live CI must pass before merge.

## 4. Fixed performance acceptance protocol

The workflow exposes a manual mode input: parallel (default, also every PR/push) or serial. Serial selects the complete suite in one runner and disables the opt-in fresh per-test databases, preserving the previous shared test fixture; both modes keep the same independent auxiliary acceptance job and aggregate coverage gate. Do not select or skip tests differently to improve the result.

After the workflow is available for dispatch, run three pairs of equivalent serial/parallel invocations at the same reviewed checkout, alternating order, with the same runner class, PostgreSQL major version and dependency versions (record actual versions and runner conditions). Use distinct disposable runner databases; no production DB. Record exact SHA, run/attempt IDs, manifest coverage, passed/skipped/error counts and unexpected skip differences, queue delays, earliest executing job start to final required gate completion, workflow wall time, and summed runner minutes separately. Both modes must pass the aggregate coverage gate and retain the same full collected and JUnit case identities and outcomes (investigate any difference). The existing real-model Phase 1 gate remains independently mandatory for candidate acceptance. Record failed/invalid pairs; do not silently discard or retry away failures.

The requested performance criterion is mean Phase 0 elapsed execution under 30 minutes across three successful comparable optimized runs, with full coverage, unchanged safety gates and a measured improvement over the equivalent serial runs. Queue time and increased runner usage/cost are reported separately. Historical 20-run results and the static simulation are not sufficient acceptance. Do not claim the target met from the first PR run alone. This is a finite validation gate, not authority to expand to four shards or additional optimization work.

## 5. Boundaries and rollback

No runtime/domain modules, migrations, production SQL/event semantics, scheduler, test assertions, test count reduction, provider/model, retention activation, or new framework. No production data. No production event-delivery optimization, migration squashing, CI cache redesign, fixed-wait modification, or further tuning proposed by this package. If a shard reveals a test-order dependency, fix the concrete test fixture without weakening its semantics; any broader production issue is a separately reviewed finding.

Rollback is workflow/test-only: restore the prior serial workflow and fixtures (or select manual serial comparison). No schema/data migration or application rollback. Do not remove the original required check or change branch protection as part of this package.


## 6. First candidate CI correction (run 49383753699)

Phase 1 and auxiliary acceptance passed. Shard 1: 2,078 passed, 7 skipped, 4 failed; all four failures came from the existing 50-iteration global outbox drain in test_phase0_event_delivery.py. Shard 0 completed 1,368/2,447 cases before the last progress line at 20:28:33 UTC; cancelled at 21:07:05 UTC. The sibling shard's full collection manifest identifies the next case as test_p2f24_feedback_attribution.py::test_control_version_blocks_delayed_or_disabled_feedback[RESET_BEFORE_OBSERVER]. This localizes the stall, not the blocking SQL statement or its root cause. The aggregate gate rejected the unsuccessful jobs as designed.

Keep the two-shard topology. In parallel CI only, isolate the event-delivery and feedback-attribution modules on separate fresh migrated databases using the same existing guarded create/drop helpers. Share the fresh database within each module to preserve intra-module history and limit setup cost. No drain bound, assertion, production SQL, or serial comparator behavior is weakened. Add verbose pytest progress, a 120-second faulthandler stack dump and a 45-minute parallel shard job timeout (90 minutes for serial comparison) so a repeat stall produces actionable evidence. Full CI and the original three-pair performance acceptance remain outstanding.


## 7. Measured reversible-adaptation bottleneck (merged PR #302)

The corrected Phase 0 run [49393526100](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49393526100) and Phase 1 run [49393525711](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49393525711) passed on head 4e0603580a0b591629a4effed8e02ff167af4608. Main merged as 05feba920dbe706452dba76a7894086e98eaf359. The aggregate verified all 4,536 collected cases: 4,520 passed, 16 skipped. Phase 0 log elapsed time 2,556.1 s (42m36s); shard 0 2,539.5 s, shard 1 1,682.2 s, auxiliary evidence 163.3 s, aggregate 10.9 s. This is a successful correctness result but does not meet the under-30-minute performance target.

The 52 tests in test_p2f25_reversible_adaptation.py took approximately 1,345 s (22m25s, consecutive verbose completion timestamps including fixture overhead) on shard 0, compared with about 81 s in PR #301's JUnit report. The 120-second stack diagnostic captured stage_suitability_revision at the candidate query in approach_suitability.py:123 during test_owner_failure_rolls_back_suitability_and_attribution; that test eventually passed in 172.68 s. These observations identify the affected execution path, not whether query planning, locks, or accumulated database state caused the slowdown.

Approved single follow-up: override this module's dsn fixture with the existing isolated_module_dsn, retaining module-local history and all 52 original cases. In parallel CI it uses a fresh migrated disposable database; serial/local behavior remains unchanged. Add only its path to the Phase 1 trigger so this test-only change exercises the existing live acceptance gate. No production query, assertion, migration, shard weight, topology, or timeout changes. Compare the next exact-head full CI result, module elapsed time, coverage and runner consumption against the above baseline. The three equivalent serial/parallel pairs and original performance criterion remain required; do not claim a speedup until measured. No additional optimization is authorized by this follow-up.


## 8. Bounded diagnostic capture (PR #303; no production optimization)

Run 49409483078 disproved the module-isolation-only hypothesis: shard 0 reached the 45-minute limit at 93%; the isolated reversible-adaptation module took approximately 30m47s and its final owner-rollback case failed. Four stack dumps pointed to the candidate-selection SQL at approach_suitability.py:123. Shard 1 (22m31s), auxiliary evidence and Phase 1 passed. The assertion traceback was lost on cancellation. Do not merge this candidate on the basis of diagnostic success.

The independent suitability-profile job runs automatically on this diagnostic PR branch and can be requested explicitly using Phase 0 workflow_dispatch's profile_suitability input (default false). It has a dedicated empty PostgreSQL 16 service named suitability_profile. It runs only the actual reversible-adaptation module for up to 12 minutes, stopping at its first failure to preserve the traceback. The regular regression suite and aggregate gate remain unchanged, unprofiled and independently required. A diagnostic capture can succeed even if its reproduction fails or times out; this is not correctness acceptance. The job timeout is 27 minutes, with a 23-minute capture step leaving time for artifact upload.

Artifact: ci-opt-01-suitability-profile (7-day retention, uploaded with always()):

- summary.json: SHA, run/attempt, server settings, reproduction result/budget, table statistics, comparison outcomes, timings, SQLSTATE on timeout/error, full-row equality status.
- pytest.log and focused-junit.xml (if pytest completes): actual test progress, first failure and 120-second stack dumps.
- activity.jsonl: three-second interval snapshots of active sessions, wait events, blocking PIDs and query text (maximum 4,000 characters per session).
- postgres.log: PostgreSQL auto_explain JSON for statements exceeding 500 ms, actual rows/buffer counts with per-node timing disabled, and lock-wait messages. A cancelled statement may have no completed plan; consult the activity log.
- candidate-queries.json and canonical/point estimated/actual plan JSON files when available: exact runtime candidate-selection query extracted from the source AST, versus only replacing its correlated view relation with approach_feedback_point_current(f.user_id,f.instance_id,f.feedback_turn_id). One committed synthetic scope with attributed evidence is chosen by matching row count. The two variants execute with the same bound parameters and read-only repeatable-read transaction, with each probe isolated by savepoint and a 90-second statement timeout. Actual plan timing and returned full-row equality are distinct observations. Missing/timeout data is recorded, never interpreted as equivalence or a speedup.

Only synthetic fixtures are present; raw plans and SQL text may contain synthetic inputs/identifiers, so this diagnostic is not enabled for real-user databases or routine PRs. No production query, lease, schema, planner setting, test assertion, sharding, or acceptance threshold is changed. The profile's overhead, bounded reproduction, one selected scope and fixed variant order preclude using it as a formal performance benchmark or broad semantic proof. The purpose is to distinguish query planning/execution, lock waits and row growth and decide whether a separately approved production correction is warranted. The original CI-OPT-01 acceptance protocol is still open.


## 9. Bounded production correction (separate follow-up to PR #303)

Run 49419076175 completed the aggregate regression and the dedicated diagnostic capture; Phase 1 run 49419076226 passed. The reported candidate comparison was 18,839 ms canonical versus 30.17 ms point validation, with identical full rows for one synthetic scope (approximately 624x). This is diagnostic evidence, not formal performance acceptance.

Replace only the candidate query's correlated validation relation in stage_suitability_revision with the existing migration 0077 point function. Preserve raw candidate selection, count, ordering, exact-request filters, scope predicates, overflow, transaction/locking and all late validation. No migration, index, planner, workflow topology or safety-gate change. The profiler can extract either source shape and reconstruct the other with the same single substitution. Candidate-level tests compare complete ordered rows and exercise invalidation and overflow; existing owner, point-validation and rollback tests remain mandatory.

Require exact-head Phase 0 and live Phase 1 gates; compare affected module timing and critical path. The earlier diagnostic limit and single comparison do not establish production scalability or the under-30-minute mean. The three equivalent serial/parallel pairs remain outstanding. Rollback is the single relation substitution; migration 0077 remains installed.
