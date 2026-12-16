# P3.5-F7 — Consolidated acceptance and residual ledger

**Disposition: implementation candidate, formal exit BLOCKED / OPEN.** 11 December 2026. Reviewed merged base `a73952168313153e9ae748b9a5a3740b5b3e2f64`, PR [#270](https://github.com/BetrayedByEthanol/Chatbot/pull/270). F1–F6c merged. No canonical story promotion, no formal original phase acceptance, no TDEV/CRA approval and no further P4-F expansion authorized by this review. [Controlling E1–E7](phase3-5-plan.md#exit-criteria) · [Supplemental stories](phase3-5-user-stories.md).

## 1. Verified baseline, separate from the new candidate

Reviewed GitHub PR merge, exact PR head `2acdf10afbfa135db1d1667867eafb1cf5e80ec0`, workflow and job metadata and actual job logs. These are historical CI results associated with that head; GitHub pull_request checkout may use its synthetic merge commit. Do not treat them as a new F7 execution.

| Evidence | Actual baseline result |
|---|---|
| [Phase 0 run 48742094794](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48742094794), [job 149836550445](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48742094794/job/149836550445) | PASS: 4257 PostgreSQL-suite tests passed, 15 skipped, one warning; separately 1743 driver-free passed, 623 skipped, one warning. Native Xvfb smoke 1 passed. Isolated calibration, relevance, deferred recovery, paired fixed-gateway and predicate measurements passed. |
| [Phase 1 run 48742094783](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48742094783), [job 149836550613](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48742094783/job/149836550613) | PASS: actual Ollama qwen2.5:0.5b, 4 durable turns, real JSONL process, generated recovery, immediate/deferred tool and exactly-once ACK. Registered real Ollama synthetic probe and registered Conversation accounting/budget denial passed. Phase 4 cross-domain drills, real-model observational affect/intent and P2-F3.4 paired live-model contention steps passed. |
| Reported Phase 1 metrics | Single CI host/model: output-ready p95 2014.41 ms, delivery p95 2103.41 ms, first measured model call 2119.4 ms. Four turns, mixed routes; not a tracing comparison, target-host SLA, first-token latency or GPU measurement. |

The full-suite pass is regression evidence, not proof that each proposed acceptance criterion has been independently exercised. Local checkout GitHub DNS, Psycopg and PostgreSQL are unavailable. F7 additions have been authored through the repository connector and not run locally; the actual new candidate CI results and artifacts must be recorded after execution. No new cloud request performed.

## 2. Gate ledger (formal candidate status)

PASS means the stated evidence actually passed; FAIL means an executed check failed; BLOCKED means a required external decision, capability or evidence is unavailable; NOT RUN means candidate execution or review has not happened. Baseline bounded technical coverage can be PASS while a larger gate is NOT RUN/BLOCKED. All seven original criteria remain controlling.

| Gate | Verified baseline technical evidence | Candidate formal status | Required remaining evidence / owner |
|---|---|---|---|
| E1 scope/authority | PASS: F1/F1b scoped roles, consent, redacted diagnostic collection; F5 exact owner approval, stale/replay/denial; F6 lifecycle and credential boundaries. | NOT RUN | New integrated real socket inspection, cross-user denial, consent withdrawal, owner receipt and launcher scenario; review outstanding individual persistent grants/retention. Authorization / all owners. |
| E2 trace/CLI | PASS: F2a/b/c bounded causal trace, qualified currentness/retrieval, text/JSON, cursor/filter/collection; F4d exact recorded usage and context allocation. | NOT RUN | Live integrated registered turn, durable delivery, operation trace and actual collection; bounded coverage, missing producer stages and measured overhead remain explicit. Conversation / Execution / Diagnostics. |
| E3 state inspection | PASS: F2 owner views and private-state regressions; F5d currentness after retraction/rejection/dismissal; F6b actual native initialization and cursor tests. | NOT RUN | Candidate regression and representative persistent UI review. No hidden reasoning or inferred expression; NOT_RECORDED stays unknown. Memory / Cognition / Affect / Relationship / Workflow. |
| E4 model management | PASS: F3 versioned registry/routing and fake OpenAI text/schema; actual local registered probe/Conversation and F4d usage in CI. | BLOCKED | Candidate local two-workload profile configuration, synthetic summary-policy probe, real Conversation restart; actual authorized OpenAI text + structured smoke or explicit operator local-only scope decision. Model Gateway / Authorization. |
| E5 budgets/responsiveness | PASS: F4 reservation/reconcile, quota/slot priority and conservative unknown/retry tests; P0/P2 generation/epoch and contending work tests; baseline real-model paired observation. | BLOCKED | Target-host pre-agreed p50/p95/queue/memory thresholds, full tracing comparison and measured representative physical contention (including actual P0 under P1/P2). New paired observation is narrower; nonmodel/global/legacy budgets, rate currency and per-category token gaps remain. Execution / Evaluation. |
| E6 admin/launcher | PASS: F5 admin state/receipts, F6a real socket with simulated child, F6b native smoke and F6c switch/depart/return fencing. | NOT RUN | Real detached launcher restart/worker claim recovery, consent/private-state, goal, cancellation, model/budget, actual lifecycle socket scenario; manual target-host GUI and deployment recovery review; remaining F5 configuration/grant/reconciliation limits. Application / owners. |
| E7 regressions/evidence | PASS: reviewed #270 Phase 0/1 workflows and affected domain regressions. | BLOCKED | Exact F7 candidate CI + artifact inspection, target-host/authorized cloud evidence or explicit local-only decision, residual decisions, verify no private artifacts, no original formal phase waiver. Evaluation / operator. |

## 3. Executable candidate evidence

- [F7 isolated live deployment](../tests/test_p35_f7_live_deployment.py) uses a new empty named disposable PostgreSQL database, actual loopback Ollama, actual detached `persona-local` subprocess, private socket, and real supervised text worker. Exercises versioned configuration, authenticated user goal/status exact replay and stale denial, registered real response/delivery recovery across restart, cross-scope access, consent and retraction, cancellation, actual lease claimant subprocess killed before executing read-only work, expiry and worker recovery (one stored result, attempt count two, released reservation), trace and observed token usage, hard quota denial, Background return and selection/successor fencing. Trusted fixture tool admission is not a new application capability. No external effects, production DB reset, fake provider or invented completion.
- Two local profiles route distinct workloads using the same installed model. Conversation is real owner-bound inference; short-summary probe is synthetic routing/connectivity evidence, not a live summary commit. Prior real and fake owner tests remain independently required.
- The [Phase 1 workflow](../.github/workflows/phase1-acceptance.yml) runs the new test on its own database and archives `p35-f7-live.json` and JUnit separately. Phase 0 still runs the entire existing regression suite including isolated benchmarks and native Xvfb; opt-in live test is skipped by default and without driver. No test gate weakened.
- Report includes actual Git checkout SHA, associated PR head where supplied, environment class, measured per-sample timing/token counts and instantaneous same-UID runtime RSS. Counterbalanced repeated fresh-conversation requests compare ERROR/no collector against DEBUG/collector; baseline still retains durable traces and some diagnostic instrumentation. Nearest-rank p50/p95 with explicit denominator and paired deltas. Both arms use same fixed profile and prompt, no cloud. No invented provider queue metric or contention claim; report labels missing queue, physical contention NOT RUN, thresholds NOT_AGREED, full acceptance false. One model/profile/provider sample is not a target hardware capacity measurement. Small CI pairs are smoke observations, not statistical precision. JUnit/JSON include synthetic test data only, no raw bearer, DSN, private prompts/response, raw provider body or arbitrary error text in the JSON report.
- Existing [budget enforcement](../tests/test_p35_f4c_budget_enforcement.py), [context and budget integration](../tests/test_p35_f4d_integrated_accounting.py), [P0 operations](../tests/test_phase0_operations.py), [P2-F3.4 paired performance](../tests/test_p2f34_performance_contention.py) and [Phase 4 cross-domain](../tests/test_phase4_integrated_acceptance.py) are independent evidence. Do not conflate deterministic reserved slot/quota enforcement with measured simultaneous physical model compute or device latency.

## 4. Target-host operator runbook

Use a dedicated local test deployment with the actual intended model/hardware, no private user DB, no production workloads. Install package with tests, start loopback Ollama, pull the explicitly selected model. Create a **new empty** database named `phase35_f7_*` using the local trusted database operator; never use an existing persona database or rerun migrations on it. Run from a checked-out reviewed commit. Supply DSN privately via environment, not command line/logs/Git. Choose a new absolute report path outside the repository. Example (operator supplies DSN privately and chosen model):

```sh
export P35_F7_RUN=1
# Set P35_F7_DB to the dedicated empty database confidentially.
export P35_F7_MODEL=YOUR_INSTALLED_LOCAL_MODEL
export P35_F7_PAIRS=10
export P35_F7_REPORT="$HOME/private-evidence/p35-f7-run1.json"
python -m pytest -q tests/test_p35_f7_live_deployment.py
```

Ensure report parent exists with private permissions; no overwrite. The test refuses a database outside the explicit prefix or containing relations. No automatic cleanup/drop of database, no provider shutdown. Uses a unique private short socket path and stops only the runtime it launched. Inspect and retain evidence, dispose only the synthetic database after review. Target-host run records its exact checkout and observations but does not self-accept E5. Capture real CPU/GPU model and memory, model revision/configuration, background workloads and resource limits separately. Agree thresholds **before** running the target-host acceptance: workload, sample count, warm/cold start, response p50/p95 and incremental overhead, actual queue delay, peak whole-process/worker/device memory, contending P0/P1/P2, loss/unknown limits. Reuse P2-F3.4 opt-in real-model workload on a *different new disposable database* (existing conftest applies migrations) with private `P2F34_REPORT`, `P2F34_MODEL`, `P2F34_PAIRS` settings. Inspect observed overlap and incomplete pairs; no universal SLA or threshold chosen here. Full tracing-off/on, actual model queue timestamp and whole-process/device measurement need additional instrumentation/evidence if demanded by the accepted measurement protocol.

Cloud run remains separate: follow the [F3c authorized synthetic probe runbook](p35-f3c-validation-closure.md#4-provider-verification-runbook-operator-only). Use an explicitly permitted synthetic-only tool-development OpenAI profile, protected local credential ref, text and structured probes; never reuse an unknown key or private data. No cost incurred by F7 local scenario. No local-only waiver inferred from the instruction to proceed with F7.

## 5. Supplemental story reconciliation (bounded implementation; formal status not promoted)

| Story | Existing evidence / primary source | Outstanding criterion or evidence |
|---|---|---|
| 145 | [F1b consent](p35-f1b-consent-collection.md), F6c scoped sessions | integrated private/denial/revocation; no broader role promotion |
| 146 | [F1 closure](p35-f1-closure.md), bounded collection and drop counters | raw prompt capture/retention and measured loss/overhead |
| 147 | [F2 closure](p35-f2-closure.md), F4d trace usage | more specialized producer telemetry and live trace |
| 148 | [F2b private](p35-f2b-private-diagnostics.md), F5d | additional owner views, actual expressed affect unknown when not recorded, retention |
| 149 | [F2c](p35-f2c-processing-diagnostics.md), F5c health | representative workload/worker and broader reconciliation |
| 150 | [F2a CLI](p35-f2a-developer-cli.md), cursor regressions | live CLI parity/runbook evidence and target scope |
| 151 | [F6a launcher](p35-f6a-local-runtime-launcher.md), [F6c](p35-f6c-authenticated-lifecycle.md) | actual restart and recovery candidate; target host and full worker progress/provider health |
| 152 | [F3c](p35-f3c-validation-closure.md) | BLOCKED real OpenAI; independent operator credential lifecycle |
| 153 | [F3a registry](p35-f3a-model-registry.md), F3c | real two-profile bounded probe; no private cloud or TDEV authority |
| 154 | [F3b routing](p35-f3b-runtime-routing.md), F3c | actual restart/revision and measured adaptive quality, mixed legacy deployments |
| 155 | [F4d](p35-f4d-accounting-diagnostics.md) | exact per-category tokenization and approved rate/currency revisions |
| 156 | [F4c](p35-f4c-budget-enforcement.md), F4d | physical contention, target measurements, cross-profile fallback/reset retry, legacy/nonmodel/global quotas |
| 157 | [F5b1](p35-f5b-authenticated-goal-administration.md), [F5b2](p35-f5b2-goal-arbitration-provenance.md) | integrated admin goal/readback; admin-origin live P0/Background scheduling still needs evidence |
| 158 | [F5a](p35-f5a-administrative-configuration.md), [F5c2](p35-f5c2-safe-retry-capability-policy.md) | stable identity/role configuration, individual grants, specialized retry |
| 159 | [F6b](p35-f6b-local-administration-ui.md), F6c | native smoke passed baseline; manual target-host GUI/restart and integrated owner workflows |
| 160 | [F5d](p35-f5d-private-state-administration.md) | pending erasure not physical deletion; retention processing/propagation, broader corrections |
| 161 | [F5c1](p35-f5c1-operational-cancellation.md), F5c2 | operational reconciliation UI, global health, individual permissions and deployment evidence |
| 162 | this ledger, new isolated acceptance | exact candidate CI/artifacts, target-host thresholds/measurements, cloud decision, residual owner acceptance |

The bounded implementation work is not formal closure. Reopen only concrete failing regressions or still-required criteria; do not silently relabel unmet work as optional. F5 individual-grant, configuration and deletion/reconciliation obligations need explicit owner resolution before formal F7 closure; automatic cleanup/audit retention remains absent. Earlier independent B15/G3c/G4/G5, C07/device, live research, Phase 2 deferred cognitive confirmation and other original P0–P6 exit gates remain unchanged. No canonical matrix totals changed. No target-host inference, cloud test, physical resource SLA, or acceptance decision asserted.

## 6. Review sequence

Merge only after exact candidate Phase 0/1 successful and F7 artifact inspection. Record actual candidate/checkout SHA, results, skips and missing evidence separately in a follow-up acceptance ledger; merge of this harness is not acceptance of its results. Collect target-host performance protocol/evidence and authorized cloud probe or obtain explicit local-only decision, resolve the residual P0 criteria, then seek operator formal acceptance. Do not proceed to P4-F expansion while F7 remains open/blocked. Rollback: this increment changes tests, workflow and documentation only; no runtime or migration changes.

## 7. Merged F7 and F7a continuation (11 December 2026)

PR #271 merged on `4caee746b300936176c40c1022aeb04344945468`; reviewed head `feb6260ac0fbabd950df63ac4586097afa89a117`. Phase 0 48749784396 and Phase 1 48749784279 passed. Actual F7 ZIP artifact 16503092976 inspected (all nine integrated checks PASS, 1 JUnit test with no failure/error/skip). This supersedes historical NOT RUN entries only for the bounded CI scenario, not the formal gate statuses. [F7a target-host validation](p35-f7a-target-host-validation.md) records the verified artifact, explicit protocol and operator runbook. Target evidence, full E5 measurement semantics, manual target deployment and cloud/admin residuals remain open. No formal phase promotion.

## 8. F7b provider verification continuation

F7a PR #272 merged with both CI gates passing; actual target-host measurements remain outstanding. [F7b verification and explicit scope decision](p35-f7b-provider-verification.md) supplies a bounded two-request synthetic OpenAI run or a zero-request operator-declared local-only record. Neither decision is assumed; cloud-live remains BLOCKED pending operator execution/review. No other formal gate promoted.

## 9. F7c administrative residuals and closure

F7b PR #273 merged; exact reviewed head Phase 0 48773398294 and Phase 1 48773398318 passed. Actual F7a target and F7b provider/scope decisions still outstanding. [F7c administrative residuals and formal closure ledger](p35-f7c-administrative-closure.md) adds bounded owner paths for selected-persona label, individual Procedure grant withdrawal and trusted unknown-effect reconciliation. Stable role/other grants/retention/health/specialized workflow and target deployment requirements remain explicit. All formal gates unchanged pending evidence and decisions.

### Consolidated closure review (16 December 2026)

See the [post-ADM-7 consolidated review](phase3-5-consolidated-closure-review.md) for verified merged CI, inspected artifact evidence, the updated E1–E7 and US-145–162 reconciliation, and finite remaining closure actions. Automated integrated acceptance passed; formal exit remains OPEN/BLOCKED. No original criterion or independent prior-phase gate is waived.
