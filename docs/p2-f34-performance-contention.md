# P2-F3.4 — Paired performance and contention benchmarks

Base main: `5e4282ec0a008f7fe2ff214c557fa3e84c38391e` (merged #160). Authority: v2.5.1, original Phase 2/Q gates, adopted [PRED-ROADMAP-01 §6.2](predictive-user-modeling-refinement.md#62-relevance-gate-and-measured-acceptance-p2-f3). This increment adds isolated measurement, not production optimization, new scheduling authority, a universal latency threshold or Phase 2 acceptance. **New CI NOT RUN at authoring.**

## 1. Verified evidence and target bottleneck

Both F3.3 [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380797) and [live CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380871) PASS. Downloaded and parsed the actual [recovery](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380797/artifacts/15291540552) and [relevance](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380797/artifacts/15290953531) JSON: 3/3 eligible completed recovery horizons recovered, 1 pending, 2 inconclusive, 4 ineligible; frozen author-draft recall 8/14, precision 8/12, misses 6/8 (4 SKIP, 2 DEFER). No claim of independent labels or generalized recovery.

[Latest F3.1 calibration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380797/artifacts/15290644304), checkout `2a23f613d86adac8fac1b324c60d756b89400669`, p2-f31-baseline.json SHA-256 `0dd5d9a161c44f4f068c9ba16fc153277c2b9900d7a1914bb5eacf9c5ba5ec80`: 15/15 cases, 12 gateway attempts, 1,114 client execute attempts. Fixed gateway, individual unpaired observations only.

| Case | Response wall ms | Context ms | ACK ms | Response execute attempts |
|---|---:|---:|---:|---:|
| Greeting | 28.406 | 14.751 | 49.686 | 25 |
| Generic explanation | 39.564 | 26.787 | 56.338 | 28 |
| Predictive mismatch | 219.535 | 166.642 | 56.972 | 58 |
| Learned approach | 2,863.891 | 1,887.604 | 983.048 | 38 |

The original #158 learned-approach response was 3,054.025 ms; the outlier repeats without real inference. Source review: [prepare_approach_projection](../src/persona_agent/approach_suitability.py) selects latest per-target revision via approach_suitability_usable, then calls approach_projection_current; commit and delivery require late checks. [Migration 0075](../migrations/0075_approach_suitability.sql) composes both attributed feedback/source views, predictive fences, and scope/version/expiry/explicit-preference checks. [Response lineage](../src/persona_agent/response_lineage.py) performs exact eligibility rechecks. Deep joins, planner/JIT costs and repeated predicate validation are hypotheses, not measured causes. Never weaken a fence, reuse an unvalidated eligibility snapshot or hold locks across inference just to improve timing.

## 2. Benchmark workloads

[Executable harness](../tests/test_p2f34_performance_contention.py) uses existing owners and real PostgreSQL transactions. Fixed mode runs six pairs per workload in CI; live mode four per workload with the existing small Ollama model. Pair order AB/BA alternates; warm-ups and fixture setup excluded from summary. No raw prompt, response, SQL parameters, DB URL, private provider data or full execution plan in artifacts.

| Workload | Baseline | Treatment | Interpretation |
|---|---|---|---|
| Learned approach (fixed and live) | Learning disabled after real delivered-feedback training | Learning enabled with usable exact-request suitability | Same request, matched training histories in separate synthetic scopes. Measures policy-condition difference, not isolated single-function causality; control itself affects other eligibility. Assert expected hint, one gateway call and actual ACK. |
| SQL diagnostics (fixed only) | Existing session default JIT | SET LOCAL jit=off | Four alternating pairs for each exact basis, usable and projection predicate, with identical arguments and true result. Read-only transaction and 30 s statement limit. Separate outer EXPLAIN ANALYZE/BUFFERS/SETTINGS numeric summary; nested SQL/JIT can be opaque. Diagnostic only; no config migration or tuning. |
| Context budget (fixed only) | 12,000 chars, 12 recent turns | 2,048 chars, 12 recent turns | Same pending turn, 14 prior delivered exchanges. Repeated preparation only, no extra inference or commit; assert verbatim latest input and total character budget. Record retained messages, SQL cost and context time, not semantic quality. |
| Contention (fixed and live) | Fresh foreground conversation, no competing operation | Same request/scope, real leased P1 Cognitive range in a different selected user/persona, same physical provider in live mode | Actual normal schedule/claim/prepare/infer/commit/complete boundaries; three closed turns, retained tail. No fake owner writes. Separate connections, assert idle connection before every model call. Rendezvous first gateway call for simultaneous dispatch, record actual intervals; no artificial sleep. |

Fixed gateway has no real provider contention. Its loaded condition demonstrates concurrent owner execution and database-side cost; gateway intervals may not overlap. Live mode measures actual overlapping HTTP request lifetimes (from the existing request observer immediately before urlopen to bounded response read), not proof of simultaneous model computation. Separate all-foreground and overlap-filtered summaries. Rendezvous waits explicitly recorded; raw end-to-end and response-minus-rendezvous proxy both reported. Same-scope mutation/lock contention, mixed goals/summaries, voice and multi-provider contention remain separate workloads. Cognitive model output is actually validated by the owner; malformed output/transport failure is recorded as rejected, watermark must remain zero and operation is cancelled via existing test cleanup. Never substitute valid fixture output on the real path or silently retry to improve scores.

## 3. Measurement contract

- Exact checkout SHA and migration fingerprint; Python, PostgreSQL, Psycopg, host machine/CPU count/memory, JIT/planner settings; live model name, digest (verified unchanged after run), size and Ollama version. Run on a dedicated host for target evaluation; CI shared-runner and warm/cache state caveats apply.
- Client monotonic ingress-to-generated and ingress-to-ACK, response/context/ACK durations, gateway wall duration, rendezvous wait, client SQL execution attempt counts/time by phase and allowlisted predicate group, message characters and retained messages. These are overlapping measurements; do not sum nested durations as independent costs. Client SQL time includes driver, network, server; not server CPU or number of nested queries.
- Actual live request wire-message characters plus numeric allowlist of Ollama response counters (total/load/prompt-eval/eval nanoseconds, prompt/output token counts). Derived ms and output tokens/s only when supplied; missing fields remain unknown. No pricing estimate. Numeric extraction wraps the existing test-only HTTP boundary without changing response bytes, model calls or production adapter. Capture no model text. No first-content measurement: existing gateway is nonstreaming; completed-generation latency is explicitly a proxy.
- Nearest-rank p50/p95 per condition and paired delta, per metric with matched denominator. Include attempted/excluded pairs, owner result and operation status; missing or failed pair never treated as zero. Small CI samples (p95 is effectively maximum) are descriptive, not stable production quantiles. Repeated paired target-host runs with larger predeclared sample size and controlled provider settings needed for acceptance.

## 4. Execute and inspect

Create an EMPTY disposable DB, install test extras and run from a Git checkout. CI creates separate databases and archives metric-only JSON for seven days.

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2performance
export P2F34_REPORT=artifacts/p2-f34-fixed.json
export P2F34_PAIRS=6
python -m pytest -q tests/test_p2f34_performance_contention.py::test_paired_performance_and_contention
```

For the actual Ollama workload, create another empty disposable DB, configure the same installed model and host for all pairs. The CI smoke model is qwen2.5:0.5b; it is not the target model. A private target-host run can use the existing qwen2.5:7b quality benchmark model or the operator's selected installed model, with more repetitions (2–30 accepted). Example:

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2performance_live
export ACCEPTANCE_OLLAMA_URL=http://127.0.0.1:11434
export P2F34_MODEL=qwen2.5:7b
export P2F34_PAIRS=20
export P2F34_REPORT=artifacts/p2-f34-live.json
python -m pytest -q tests/test_p2f34_performance_contention.py::test_paired_performance_and_contention
```

The existing two workflows publish p2-f34-fixed-performance and p2-f34-live-performance. Artifacts include warm-ups, raw numeric pairs, summaries and contract_passed; partial reports diagnostic only. The normal full suite executes pure metric helper tests and skips opt-in benchmark. Two pure metric tests were exercised on the extracted helper definitions locally (PASS); no local full PostgreSQL or Ollama run. The live CI job budget is provisionally raised from 25 to 40 minutes to accommodate the extra real requests, not a change to model/runtime timeout policy. The complete CI path remains NOT RUN at authoring.

## 5. Decision boundary

After inspecting actual paired evidence, choose a targeted optimization only with unchanged output/source authority tests and equivalent repeat measurement. If default-vs-JIT-off improves the exact predicate, investigate function/view planning or narrowly scoped configuration before considering any global change. If live overlap worsens response latency, measure provider queueing and resource admission before proposing a shared physical-model policy; P0 resource reservations are not proof of foreground responsiveness. If context budgets reduce cost but omit necessary evidence, do not accept them on latency alone. No numerical threshold, provider selection, production setting, schema, new scheduler, mandatory classifier, or deployment acceptance adopted. Independent labels, fresh unseen confirmation, target-host quality/latency and original Phase 0–2/Q criteria remain F3.5 gates.
