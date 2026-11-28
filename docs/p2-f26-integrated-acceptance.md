# P2-F2.6 — Integrated affect and approach-learning acceptance

Baseline: merged [#156](https://github.com/BetrayedByEthanol/Chatbot/pull/156) (`cc55a15`), final head `aa559f5`. Verified [contracts CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46200338594): 2,664 passed / 3 skipped, 23m 44s; [live CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46200338593) PASS. F2.6 is a **candidate — NOT RUN / NOT ACCEPTED**. No production runtime changes, migration, new owner, scheduler or phase-exit declaration.

## Integrated scope

| Increment | Merged bounded evidence | Residual |
|---|---|---|
| [F2.1](p2-f21-affect-separation.md) #152 | Independent reaction, user-affect cue and persistent compact mood; no automatic mirroring | General semantic appraisal, calibration, AffectSchema decision DEC-04 |
| [F2.2](p2-f22-contextual-reappraisal.md) #153 | Exact self-negation barrier; tentative mismatch expression and historical diagnostic | General retrospective/semantic correction and ordinary situational appraisal |
| [F2.3](p2-f23-delivered-approach.md) #154 | Exact final text delivery descriptors and ingress-control/source pins | Multi-turn, voice, host/owner routes and semantic style |
| [F2.4](p2-f24-feedback-attribution.md) #155 | Exact adjacent reports; target, descriptor matching, unknown and contradictory abstention | Broader causal attribution and correction |
| [F2.5](p2-f25-reversible-adaptation.md) #156 | Immutable scoped suitability, two comparable reports, explicit precedence, 30-day window, revision and control fences | General comparability, effectiveness and calibrated policy; adapted outputs excluded from positive learning |

The previous individual tests run in the full PostgreSQL suite. The [new integration module](../tests/test_p2f26_integrated_affect_learning.py) combines the owners on actual scoped input, output, event and lease paths with fresh DB connections. No learned state inserted directly by a fixture. Fixed training replies and scripted user feedback are synthetic, not evidence of human preference or real effectiveness.

### Cross-domain scenarios

1. Cold start -> two separately delivered comparable responses and actual adjacent reports -> Relationship owner revision. Establish an independent tentative Cognitive expectation through existing leased reflection. User reports sadness: immediate reaction before observer, tentative user-affect after observer, baseline persistent mood unchanged.
2. Same actual generated reply consumes both the independent user-affect cue and learned presentation suggestion. A later exact user correction masks the cue before asynchronous appraisal; stale reply delivery and replay rejected, independently supported suitability remains current. No implied opposite emotion.
3. Independently reported success contradicts a prior tentative expectation. Actual foreground context contains gentle optional surprise, not learned approach. Later Cognitive commit and Emotion diagnostic reference original evidence, no mood contribution. Suitability unchanged; fresh session retains the applicable approach without stale emotion/surprise.
4. Durable replay from fresh connections needs no second foreground model call. Same-user other persona starts cold, reselect restores eligible learned state. Disable suppresses use, re-enable requires a fresh input and valid evidence, explicit preference overrides even before observer; reset preserves explicit preferences and ordinary mood but excludes old learned generations. No goal creation.
5. The same suitability source supports one generated application response and one started speech response. Withdraw an actual supporting feedback source through Memory: re-offer, text ACK and replay denied; late PLAYED callback is historical playback evidence only, not delivered response or new approach evidence.

A real-model test additionally captures six actual model-boundary requests and replies on synthetic input. The probe deliberately uses the supported plain text gateway path (not optional intent enrichment) and fixed training/cognitive fixtures; real model outputs are observed, not supplied as new learning support. No auto-graded semantics or extra evaluator inference.

## Run and inspect

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2affect
python -m pytest -q tests/test_p2f26_integrated_affect_learning.py
```

Use a new empty disposable database per test invocation; the session fixture applies all migrations. The optional live probe runs in the existing live CI workflow on a separate disposable database with its already-running Ollama server and configured model. Locally, after provisioning another empty database and a pulled model:

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2affect_live
export ACCEPTANCE_MODEL=qwen2.5:0.5b
export ACCEPTANCE_OLLAMA_URL=http://127.0.0.1:11434
export P2F26_LIVE_REPORT=artifacts/p2-f26-observational.json
python -m pytest -q tests/test_p2f26_integrated_affect_learning.py::test_live_p2f26_observational
```

CI archives `p2-f26-observational.json` even if an assertion fails after the probe starts. Contains synthetic model inputs, returned model text, final persisted response, exact identifiers, delivery status, individual gateway durations and explicit review criteria. A generated-invalidated response is clearly marked and is not user-visible delivery. `contract_passed` indicates only the actual integrated assertions; `behavioral_accepted` remains null. The default contracts suite skips this opt-in probe. Do not log real-user data with this synthetic harness.

## Acceptance and residual disposition

| Gate | New candidate evidence | Status |
|---|---|---|
| A-PRED-1/2 | Combined affect/approach and independent cognitive mismatch, exact source withdrawal, no recursive positive learning or superseded output | NOT RUN |
| A-PRED-3 | Actual application offer/ACK, speech late callback, replay and existing F1.6 leased recovery tests | NOT RUN for new cases |
| A-PRED-4/5 | Selection switch/reselect, opt-out/re-enable/reset, explicit preference precedence, one foreground call per observed new reply | NOT RUN |
| Behavioral expression | Human review of direct sadness, correction, cognitive mismatch and useful/accurate concise answers | NOT ACCEPTED; live report and independent reviewer required |
| P2-F3 | Held-out routing precision/recall, missed appraisal, recovery, unnecessary retrieval, p50/p95 latency with denominators and agreed baselines | OPEN; six gateway observations are not a benchmark |

GAP-01/03: bounded pilot implemented; F2.6 integration and expression/effectiveness review pending. GAP-13: attributable approach feedback and small reversible presentation adjustment now exist; general error diagnosis, measured recurrence reduction on novel cases, owner-approved repair and independent effectiveness remain open. GAP-06/20 broader cognitive continuity and post-session review remain partial. US-038/039/082/086/106/117/118 remain partial; US-040 original core I is not completion of all PRED extensions. Preserve the 124-story status counts and original Phase 0–2 acceptance gates, Q gates, DEC-04 and 07B3/DEC-03 release-scope requirements. No target-host quality or latency claim from static review or the small CI model. After F2.6 technical verification proceed to P2-F3, not Phase 2 exit.
