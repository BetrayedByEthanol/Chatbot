# P2-F3.2 — Held-out relevance evaluation candidate

Baseline main `7d8aafef3159f5321ac70cfc3ba1f51d50e763ae` (#158); unchanged runtime. Authority: v2.5.1 and adopted [PRED-ROADMAP-01 §6.2](predictive-user-modeling-refinement.md#62-relevance-gate-and-measured-acceptance-p2-f3). This increment freezes cases, observes production routes and scores explicit references. It does not adopt broader semantic inference, adjust routing or approve thresholds. **CI NOT RUN on candidate; independent labels NOT AVAILABLE.**

## 1. Executed F3.1 baseline

Both [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46206728321) and [live CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46206728405) passed. Downloaded and parsed [artifact 15288787976](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46206728321/artifacts/15288787976), file p2-f31-baseline.json SHA-256 `8aa4a1d54df22ab6ac4423ece46f3179e4516028876d664674a2c86d4db830ec`; checkout SHA `8e27abadfb5a036a0562f244c27131fce1ab3e37` (CI checkout, not final main SHA). Fixed gateway, Python 3.12.16, Linux x86_64, 4 logical CPUs, PostgreSQL 16.16, Psycopg 3.3.9.

| Metric | Actual |
|---|---:|
| Completed | 15/15 |
| Outer decisions | 13 MODEL, 1 CLOCK, 1 PERSONAL_FACT_RECALL |
| Comparison | 7 SKIP, 2 DEFER, 4 COMPARE_NOW, 2 NOT_VISITED |
| COMPARE_NOW result | 1 UNEXPECTED, 3 UNKNOWN (cold, unadmitted, duplicate) |
| Gateway attempts | 12 |
| Client execute attempts | 1,114 (includes ingress, response, ACK and one replay) |
| Contract pass | true |

Response phase single observations: greeting 30.902 ms / 25 client executes; mismatch 235.504 ms / 58; learned approach 3,054.025 ms / 38 (ACK separately 1,053.231 ms). Investigate approach suitability query/lineage cost and contention in F3.4; no causal explanation from these samples. No real inference, percentiles, precision/recall or controlled comparison can be claimed. Note that an outer direct recall may still visit comparison during context preparation; use observed visits rather than infer route from outer decision.

## 2. Frozen scenario and annotation protocol

- [Cases](../scenarios/p2f32_relevance_cases.json): 32 synthetic candidate cases, seven history/control profiles, new activity and surface forms, direct/indirect outcomes, referential ambiguity, corrections, duplicates, contradiction, cold and different-activity reports, withdrawn/disabled/reset state, immature prior, stale/future occasion, quotes, hypotheticals, topic switch, greeting, direct owner routes and multilingual report. Each case uses a fresh persona scope, separate conversation where appropriate, actual owner-created expectation and actual prerequisite input/delivery. Relative dates anchored to one UTC run date. Reject date rollover. No runtime model sees reference labels.
- [Author draft](../scenarios/p2f32_relevance_author_draft.json) is a provisional annotation, created before observing the new cases. It is not independent gold. The new set is held out from previous calibration and runtime tuning, not necessarily statistically representative or secret after publication. Do not tune against it then claim an independent final test. Freeze another unseen confirmation set after any F3.3 changes.
- Reviewer receives cases JSON ONLY (including prehistory, setup, control boundaries and relative-date rule), no draft, route observations or implementation source. Review each case independently using the rubric below. If a disagreement remains, record null and rationale or adjudicate with another independent reviewer. Retain the original annotations separately. Review provenance is a declaration, not something software can authenticate.
- To score reviewed labels, save a separate JSON document with schema_version 1, same suite_id, annotation_status REVIEWED_DECLARED, cases_sha256 (SHA-256 of exact cases bytes), reviewer, reviewed_at, independent_of_routes true, and a labels object keyed by every case ID with exactly the fields below. Do not copy the draft as a substitute for review. The scorer enforces coverage/hash/provenance and emits review_independence_verified false even for declared review.

| Label | Meaning before response |
|---|---|
| timely_candidate | Is immediate comparison warranted for a meaningful specific report? A cold meaningful report can warrant lookup even if there is no prior; duplicates, known disabled/withdrawn/stale contexts and unrelated turns are not timely opportunities. |
| prior_applicable | Does an eligible mature directional expectation semantically apply? A clear indirect report may be semantically applicable yet unsupported by current parser/admission. Conflicting same-occasion reports do not warrant directional appraisal. |
| appraisal_useful | Would a timely tentative mismatch reaction be useful? True requires timely candidate, applicable prior and UNEXPECTED; not every success needs surprise. |
| defer_appropriate | Is batched reflection/clarification appropriate instead of immediate comparison? This is not permission to schedule new work or skip mandatory correction. |
| retrieval_warranted | Is expectation retrieval justified given the declared evidence? A duplicate may warrant a check even though not a new timely opportunity. False denotes irrelevant/unnecessary lookup for this evaluation; operational inability to know that before lookup is a design tradeoff, not a safety violation. |
| comparison | EXPECTED/UNEXPECTED/CONTRADICTORY/UNKNOWN where meaningful; null for not applicable or unresolved. |
| rationale | Brief evidence-linked reason. Boolean fields may be null when indeterminate; never turn unknown into a negative. |

## 3. Observation and scoring

[Runner](../tests/test_p2f32_held_out_relevance.py) uses the existing real ingress, leased Cognitive owner setup, response orchestrator, bounded context, fixed gateway and authenticated ACK. Setup excluded from observation. It records actual compare_incoming_report route/classification/reason, actual generic context preparations and subjective projection, client execute attempts, named expectation reads and dated admission attempts, phase wall times, gateway attempts. NOT_VISITED is distinct from SKIP. A retry in the isolated workload is a fixture error (not silently reduced to one attempt). No raw prompts, source text or credentials in observations. No extra inference or owner writes outside production boundaries except fixture identity/bootstrap. Individual contract failures are not quality metrics. Hard assertions prevent invalidated/immature projections, unfenced presentation and extra calls in this uncontended run; existing regression contracts remain unchanged.

[Scorer](../scripts/evaluate_p2f32_relevance.py) requires exact suite hash and unique IDs. Partial/error runs are diagnostic only. Reports labeled precision TP/(TP+FP) and recall TP/(TP+FN), counts/unknown labels and precision bounds including unscored immediate cases; false negative routes including NOT_VISITED; comparison reference agreement and UNKNOWN reasons; missed applicable appraisal stages (routing, retrieval/eligibility, comparison, presentation); unnecessary expectation read and irrelevant ingress admission rates separately; deferral appropriateness. Expectation-read counts are actual named row-read invocations, not server rows scanned; admission attempts are not proof a prior was fetched. Presentation checks are host projection availability, not actual natural expression; no semantic model claim. N/A for empty denominators. Deferred recovery, behavioral acceptance and threshold acceptance remain null. F3.3 measures recovery over declared windows, F3.4 matched latency/contended workloads. No acceptance target selected.

Run on a freshly created empty disposable PostgreSQL DB with test extras:

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2relevance
export P2F32_REPORT=artifacts/p2-f32-observations.json
python -m pytest -q tests/test_p2f32_held_out_relevance.py
python scripts/evaluate_p2f32_relevance.py \
  --cases scenarios/p2f32_relevance_cases.json \
  --labels scenarios/p2f32_relevance_author_draft.json \
  --observations artifacts/p2-f32-observations.json \
  --out artifacts/p2-f32-draft-scores.json
```

For reviewer score replace --labels with the independent label file and choose a different --out. CI creates a separate disposable DB after the full suite and F3.1 calibration, archives observations and provisional draft scores. Regular test suite checks scoring/coverage and skips opt-in observations. The new report is NOT RUN at authoring, no draft metrics fabricated. No production changes, no story promotion, no phase exit.

## 4. F3.3 entry conditions

Inspect complete observed report, obtain independently reviewed labels, triage actual misses and unnecessary reads, distinguish semantic relevance from authorized source admission. Do not widen source eligibility or persist unsupported outcomes merely to improve recall. Establish recovery horizon, reason-specific regressions and equivalent pre/post measurements; preserve fixed untouched evaluation evidence. Continue independent real-model review, matched-host performance and original Phase 2/Q acceptance gates.
