# P2-F3.1 — Existing processing routes, inference costs and evaluation baseline

Baseline: merged [#157](https://github.com/BetrayedByEthanol/Chatbot/pull/157), main `70d2dd2`, tested PR head `0b299eb`. This is a source audit and evaluation-only calibration candidate, not an architecture amendment or a production routing change. Authority: v2.5.1, the adopted [PRED-ROADMAP-01 §6.2](predictive-user-modeling-refinement.md#62-relevance-gate-and-measured-acceptance-p2-f3), and existing owner/fence contracts. Proposed universal timing/classification schemas and DEC-04 are not adopted.

## 1. Verified existing baseline

| Evidence | Actual result | Interpretation |
|---|---|---|
| #156 final head [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46200338594) | 2,664 passed / 3 skipped, 1,424.56 s | Prior full-suite regression |
| #157 final head [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46203133196) | 2,666 passed / 4 skipped, 1 warning, 1,639.65 s; no-Psycopg 1,008 passed / 291 skipped | New combined integration passed; runtime is not per-turn cost |
| #157 [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46203133244) | PASS, configured small Ollama model; artifact listing includes p2-f26-observational (15286985790) | Actual synthetic probe executed; artifact contents/independent semantic rating not inspected |
| #157 slow tests | F2.6 combined fixture 174.39 s, application/speech 20.44 s; 07B2 affect scale 27.16 s, foreground scale 20.32 s | Whole test incl. setup/worker/DB work, not response latency |

The two CI suite durations are different workloads on unpaired runners. No regression cause, inference price, target-host latency or acceptance threshold can be inferred from them. Keep the prior 07B2 scaling and model quality evidence rather than rebranding it as F3 measurement.

## 2. Foreground route inventory (static actual code)

| Boundary | Executed behavior | Normal model calls |
|---|---|---|
| `conversation.ingest_text` | Authenticated durable turn, selection, dialogue/intent evidence, event/outbox, learning admission, correction notices; exact dated report pins prior expectation/forecast under authority | 0 |
| `response_orchestrator.respond_to_user_text` / `response_decisions.decide_response` | Persisted input, high-precision CLOCK, PREFERENCE/PERSONAL_FACT/ENTITY/MEANING/KNOWLEDGE recall and ENTITY_REPORT, adjacent delivered entity clarification; canonical owner response | 0 for supported direct routes |
| Explicit TEXT_ANALYSIS | Authorized leased tool, bounded immediate wait and later follow-up; application sessions denied this route; not a mandatory LLM pass | 0 primary LLM |
| `conversation.prepare_text_context` -> explicit goal/meaning-change/procedure guidance action | Host response at existing domain boundary when adaptive flags enabled by orchestrator; no model-generated authority | 0 |
| Generic `respond_to_text` | Lookup/replay first, scoped bounded context then gateway and short fenced commit; optional `should_interpret_with_model` selects generate_interpreted instead of generate | 1 normally |
| Stale historical context | One reprepare/retry after stale commit, possibly reuse competing durable response; other errors not blindly retried | up to 2 on one call |
| Delivery/replay | Actual adapter ACK, exact lineage check, idempotent replay; no new generation for reusable saved generic response | 0 |

Forced model mode in the local acceptance host bypasses the outer direct dispatcher and is not the normal adaptive route. Model-assisted intent enrichment is a single alternate call, not a cheap classifier followed by a second response model. Ollama uses nonstreaming /api/chat and reads the whole response before returning; the adapter does not expose provider token/compute counters. Measure completed gateway wall time and characters separately from tokens, cost and first-content latency. No provider pricing estimate.

### Context and relevance routes

- The generic Context Builder defaults to 12 recent turns / 12,000 characters, with validated ranges 1–64 and 512–48,000. Recent delivered messages, temporal/dialogue state, explicit instructions and authoritative owner evidence precede optional presentation. No foreground vector search requirement.
- Memory and episode blocks have their own lexical/relevance gates, prior-user-turn fallback only when Memory/episode provide no evidence, focused-topic recall and summary watermark handling. The cutoff convergence loop may reassemble the prompt and reuse per-build results at identical budgets. Do not count helper invocation as retrieval; measure actual lookup separately.
- Affect block uses a cold-state existence guard, at most 20 preference candidates and bounded stale mood replay (128 appraisals); whole affect contribution capped at 650 chars. Current self-report/reaction and correction remain distinct. Goal/Reflection and Procedure contributions use remaining budget and scoped evidence. These probes are not automatically bypassed for greetings.
- `prediction_lifecycle.comparison_route`: exact supported dated report -> COMPARE_NOW; recognized ambiguous phrase -> DEFER; other input -> SKIP. DEFER/SKIP do not query expectation state inside comparison. Exact reports can incur admission/pinning queries at ingress, then current eligibility checks, exact/latest expectation reads and abstention at response preparation. Direct routes can bypass comparison altogether (NOT_VISITED, never count as SKIP).
- `subjective_context.prepare_subjective_projection` optionally contributes at most 420 chars with exact comparison fence and retained input; `approach_suitability.prepare_approach_projection` at most 360 chars after other context, minimum room 220, exact matching current request and at most one suggestion. No extra inference. Known abstentions: missing prior, unadmitted/disabled, duplicate occasion, unavailable source/expectation, insufficient maturity, changed revision, unsupported/ambiguous input, lack of budget/eligibility. Projection absence alone does not identify a specific reason; future diagnostics must not invent one.
- Mandatory corrections, authorization, explicit preferences, actual delivery and domain fences are not optional optimization candidates.

## 3. Background and optional inference inventory

| Owner/path | Cost boundary and guard |
|---|---|
| Emotion/Relationship `affect_observers.run_affect_tick`, explicit `memory_extraction.run_extraction_tick` | Bounded SQL-only authenticated input consumers, atomic owner effect/ACK, deferred if inactive. Not separate LLM calls. |
| `automatic_cognition.CognitivePolicy`, `cognitive_engine.run_cognition` | Default foreground min 3 closed turns, retain 1, max 8; Background minimum 1. One generation for newly claimed range; durable committed replay skips model. Watermark, source and lease authority. |
| `automatic_summaries.AutoSummaryPolicy`, `summary_memory.run_summary` | Default min 8, retain 2, max 8; one call per newly summarized range, durable completed replay skips. Distinct from reflection; overlap is a cost hypothesis, not a reason to merge owners. |
| `goal_autonomy_worker`, `goal_autonomy.run_goal_evaluation` | Owner-selected eligible decomposition job, one gateway call per attempt. `goal_semantic_review.review_pending_subgoal` is separate gated review, not a universal conversational pass. |
| `operation_scheduler.claim_operation` | Priority and capacity reservations; cognitive, summary and goal evaluation constants use shared logical cognition.llm resource. P0 reserve applies to queued operations. Synchronous foreground `respond_to_text` does not itself claim this resource; shared provider/hardware contention is not ruled out by P0 reservation tests. Measure actual pressure before proposing admission changes. |
| `semantic_classification.diagnostic_for_turn` and `behavioral_evaluation.run_scenario` | Optional SHADOW_AFTER_DELIVERY evaluation, not default runtime authority. Earlier semantic model comparisons and independent review remain separate. |

Worker polling, retries, provider startup, model loading, concurrent execution and speech/TTS are not measured by the initial isolated foreground calibration. F3.3/4 must measure actual admitted work, model attempts/replay, queue delay, missed/deferred horizon and competing foreground performance, not infer them from scheduler configuration.

## 4. New executable baseline

[Evaluation-only test](../tests/test_p2f31_processing_baseline.py) exercises the actual orchestrator and DB owner paths on a fresh disposable database: 15 synthetic calibration cases (clock, canonical unknown recall, greeting/replay, explanation, enriched intent, direct affect/correction, cold/disabled report, ambiguous report, unrelated with prior, mismatch, duplicate, learned approach, explicit goal proposal). Fixture history uses existing leased Cognition and delivered-approach/feedback owners. Setup and connection creation excluded from measured phase durations.

The observer is test-local, does not alter return values or repeat model/SQL work. Record exact checked-out SHA, environment, case count, actual outer route, comparison visits/classifications/reasons, exact helper attempts by phase (including report pin and expectation read), explicit client Cursor.execute attempts, context sizes/fence flags, model gateway method/call count/characters/duration, generation and ACK durations, generic replay cost. Real provider option records actual encoded-message character count via existing request observer. SQL counts exclude server-internal functions, transaction protocol and rows scanned. Helper timings overlap response timing; never sum them as independent stages. Direct route context preparations through imported aliases may not hit the generic preparation wrapper; record absence, not zero work. Artifact contains no transcript, prompt, source text, connection string or credentials.

The fixed gateway tests hard call contracts and eligible/unknown/duplicate routing; it is not an inference latency measurement. The live option uses the configured Ollama adapter, with single-call enrichment if appropriate. No automatic semantic scoring. One observation per heterogeneous case is not a representative workload or p50/p95 estimate. Calibration cases must not be used as held-out labels.

Run locally on an EMPTY disposable database from a Git checkout with test extras:

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2baseline
export P2F31_REPORT=artifacts/p2-f31-baseline.json
python -m pytest -q tests/test_p2f31_processing_baseline.py
```

For optional actual gateway observation, create a separate empty database and set P2F31_MODEL to an already installed Ollama model, ACCEPTANCE_OLLAMA_URL as applicable. Never compare those timings to the fixed gateway as a causal performance improvement. The existing contracts CI runs the calibration in a separate newly created DB after the full suite and publishes the metric-only JSON; default suite skips the opt-in case and runs the pure count test. Report writes after setup, including partial measured observations on assertion error. No new mandatory production inference or telemetry.

## 5. Residuals and decisions for F3.2–5

| Question | Existing evidence / limitation | Next |
|---|---|---|
| Immediate relevance precision/recall | Exact pilot grammar and contracts; no independent labels | F3.2 label before seeing routes; confusion counts incl. NOT_VISITED and abstention |
| Missed timely appraisals | Projection only supported exact reports; broad indirect achievements may SKIP, ambiguous may DEFER | F3.2 label eligibility/timeliness independently; F3.3 isolate routing/retrieval/comparison/presentation failures |
| Deferred recovery | Watermarked batched cognition exists; supported deterministic reports are narrow | F3.3 observe declared horizons, recovery vs pending/inconclusive, no retroactive timely appraisal |
| Unnecessary retrieval | SKIP avoids expectation lookup inside comparison, not every context query or ingress join | F3.2 measure on labeled irrelevant turns; distinguish admission, comparison, and other owner reads |
| Interactive latency/context | 07B2 isolated scaling and F2.6 observational gateway timing exist | F3.4 matched paired workload/model digest, hardware, provider warm/cold, repeated samples p50/p95, contention, query/queue/budget detail |
| Behavior/quality | Prior F2.6 artifact and MVP-03C target-model rubric; no independent verdict here | Independent review, F3.5 residual/phase acceptance and Q evidence |

F3.1 chooses an evaluation-only instrumented baseline rather than a runtime route registry, logging service, classifier, speculative prefetch or new priority policy. Calibration sample composition, counts, measurement boundaries and no raw text publication are provisional measurement decisions. No accuracy, latency or recovery target is approved; agree thresholds against baseline and independently labeled evidence before acceptance. No story status promotion, deployment authority or Phase 2 exit. F3.1 candidate calibration NOT RUN at authoring.
