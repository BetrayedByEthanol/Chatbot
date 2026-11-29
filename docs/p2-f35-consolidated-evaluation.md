# P2-F3.5 — Consolidated Phase 2 evaluation

Reviewed main `6aed244ee944f99d94bfcdaac913fbbe3f4ea8da` (#163); final PR head `5b6f81a1926f19a33988f743d5cf8e883d414afb`. Authority: **Persistent Persona Agent Architecture v2.5.1** (12 November 2026), §14, §§17–20 and approved PRED-ROADMAP-01; reconciled master backlog (22 November 2026). Review of the measured baseline is complete. This documentation candidate has not yet run CI. No implementation status promotion, phase exit, release approval or adoption of unrelated proposed refinements.

## 1. Disposition

- **Original Phase 2 technical demonstration: PASS (bounded synthetic PostgreSQL evidence).**
- **P2-F1.1–6, F2.1–6, F3.1–4b: merged, technical CI PASS.** F3.5 consolidates evidence; its merge closes the planned evaluation increment, not the formal acceptance gate.
- **Formal Phase 2 exit: BLOCKED.** General confirmed cognitive continuity/affect/retrieval criteria are incomplete, actual live Cognitive proposal success is not demonstrated in the F3.4 workload, independent labels/review and target-host thresholds are absent. Do not treat safe rejection as successful learning.
- **Phase 0–1 operator acceptance, Q01–Q08 and applicable release-scope governance: OPEN.** Phase 3 implementation review can use existing slices but its exit remains dependent on Phase 2. No remote or real-user deployment approval.

## 2. Executed technical integration

[Contracts run 46269730811](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811), [JUnit artifact 15313784253](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15313784253): parsed actual XML, 2,735 tests, 2,725 passed, 10 skipped, 0 failures, 0 errors, 1,440.151 s total suite (not interactive latency). Seven skips are opt-in F2.6/F3.1–4b probes with separate completed artifact steps; three skipped optional ONNX/ASR tests require NumPy. [Live run 46269730777](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730777) PASS, including small-model integrated acceptance; not a target-model or independent behavioral verdict.

Architecture §14 explicitly requires long conversation surviving compression/restart and two independent cognitive updates not overwriting each other. [P2-08](phase2-08.md) and [actual integration suite](../tests/test_phase2_acceptance.py) latest JUnit entries:

| Case suffix (test_phase2_) | Result | Duration s | What is demonstrated |
|---|---|---:|---|
| same_conversation_independent_domain_updates_and_restart | PASS | 12.989 | Concurrent summary and Cognitive operations, both watermarks at 8, durable episode/reflection, Memory/Emotion/Relationship independence and scoped retrieval |
| 50_turn_compression_topic_restore_and_provenance | PASS | 2.918 | 50 original turns, six summary ranges, watermark 48, bounded context, topic restore and exact original evidence |
| switch_defers_other_domain_events_without_cross_persona_leak | PASS | 5.569 | Generation switch, deferred owners, reselect/replay and no other-instance mutation |
| foreground_selectivity_does_not_run_background_models | PASS | 0.076 | Unrelated input avoids optional inference/history |
| background_inference_cannot_block_new_foreground_turn | PASS | 0.318 | Held Cognitive gateway does not block later authoritative foreground input |

Tests reconstruct across fresh database connections; no claim of a full external service/process kill or disaster-recovery exercise. Deterministic gateways validate persistence and owner contracts, not actual language/affect quality. Existing F1.6 cross-session owner/recovery, F2.6 affect/adaptation, 07B2 logical source/lineage invalidation and separate attention tests retain their bounded evidence. Re-run the existing full contracts suite rather than create a duplicate P2-08 harness.

## 3. F3 measurement ledger

The current numeric artifacts report CI checkout SHA `3f310d2cead96533aca0cbbb2b0a46a3fc1ec7d0` (PR merge-ref, not main merge SHA). Fixed and live runners: Python 3.12.16, Linux x86_64, 4 logical CPUs, PostgreSQL 16.16, Psycopg 3.3.9. Migration fingerprint `a0ac1e830daef4ec95a7a8463430f88b9b18675a721bb94bad963e4349bb687c`. Live: qwen2.5:0.5b, digest `a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67`, Ollama 0.40.19. Numeric files were parsed, not merely listed. SHA-256 of extracted bytes and provenance:

| Artifact (latest #163) | Extracted file | SHA-256 |
|---|---|---|
| [JUnit 15313784253](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15313784253) | postgres-contracts.xml | ac283b0ae68de01c812f6d0a24829c79b2fd459148cf5d0253dbb4e3ead0ffe6 |
| [F3.1 15314590816](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15314590816) | p2-f31-baseline.json | 42ed561954639afd8f9925b82cac47fd1f32b1456c3f091db504a85fbe8fb97f |
| [F3.2 15314482236](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15314482236) | p2-f32-observations.json | bc660035b7dc80a15e50a0b22e46f2e07199fb5e666bf79932e53b459594eddf |
| same F3.2 | p2-f32-draft-scores.json | 628f97f257222eb6d346f6b33b243ff8105121585c53d1d9838cb9f4004b3323 |
| [F3.3 15314168528](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15314168528) | p2-f33-recovery.json | b0e8501d1fd3b75a9e95bbc075bb8e12c1c77641ca79983ecb255d5fdd09c873 |
| [F3.4 fixed 15314412644](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15314412644) | p2-f34-fixed.json | 2915a3ea693fb5d27ccb04d92877ec5e9f14e05a7797ad03fbe903d02cd0ce31 |
| [F3.4 live 15313238346](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730777/artifacts/15313238346) | p2-f34-live.json | e98088268bcaf3b84a8be4234a143912a0f156f0a2aa7f3bc867f2607908ee05 |
| [F3.4b 15314950083](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15314950083) | p2-f34b-feedback.json | 9438d8b932a2f36b6e574e604922ed62b307c36095fdcfba90235551773215c9 |
| [F2.6 live 15313826495](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730777/artifacts/15313826495) | p2-f26-observational.json | b4095dee29da4f8dbbe50ca12c20394a00c3b5b43c2e995691b56f18f534659a |

Artifacts may expire. Preserve hashes, numeric summaries and original workflow identity; no synthetic transcript or raw prompt committed here. F2.6 report is identified by its artifact/workflow; it lacks the full numeric benchmark checkout metadata. F3.1: 15/15 completed, 12 gateway attempts, 1,114 client execute attempts. F3.2 cases hash `2bad6e6a056d00583a019002858196097c22d9252f6da342fce8827de2371e20`; author labels hash `5745696dec1aa711979fbfc9af2b0ea1d6570d89a4746c48a00cdb5e21f69322`.

### Relevance and deferred recovery

| Metric | Baseline #159 | Latest #163 | Disposition |
|---|---:|---:|---|
| Immediate precision | 8/12 | 8/12 (66.7%) | AUTHOR_DRAFT, not independent gold |
| Immediate recall | 8/14 | 8/14 (57.1%) | Six misses, all routing |
| Missed immediate appraisals | 6/8 | 6/8 (75%) | Four SKIP, two DEFER (formerly all SKIP) |
| Unnecessary expectation retrieval | 1/17 | 1/17 (5.9%) | Named read attempt, not rows fetched |
| Comparison reference agreement | — | 12/18 | Provisional reference |
| Appropriate deferral | — | 4/7 | Provisional reference |
| Deferred recovery | NOT RUN | 3/3 | Separate author-defined eligible completed horizons, not F3.2 recovery |

All 32 frozen cases completed; 14 timely, 15 not timely, three indeterminate. Actual routes: 12 COMPARE_NOW, 7 DEFER, 11 SKIP, 2 NOT_VISITED. TP8/FP4/FN6/TN11 on determinate timing labels. Seven UNKNOWN comparison reasons: duplicate 1, no preexisting expectation 3, source not admitted 1, expectation unavailable 1, insufficient expectation 1. 17 expectation-read attempts, 12 report-admission attempts (3/17 irrelevant), 30 gateway attempts. Cold and duplicate checks may be warranted even when no timely appraisal applies; do not optimize the provisional precision by bypassing authorization or deduplication.

F3.3 explicit deferral uses four delivered turns in one conversation then one completed default-policy leased range. Three eligible cases recovered (1,024.149–1,059.715 ms client wall time including synthetic setup/turn processing after original input), each one comparison and diagnostic, zero retroactive subjective output. One pending, two inconclusive, four ineligible; excluded separately. No automatic dispatch-time guarantee. F3.2 misses are not thereby recovered. Original workload lacks trusted local receipt timezone; two formerly missed shapes now defer appropriately for unavailable timezone, not improved recall. Broader referent resolution, non-first-person outcomes, multilingual input and clarification-based admission remain open. No reviewed labels, fresh unseen confirmation, accepted thresholds or independent real-model natural expression.

### Performance and model reliability

| Fixed gateway response p50/p95 ms, 6 pairs each | #161 / 0075 | #162 / 0076 | #163 / 0077 |
|---|---:|---:|---:|
| Enabled | 2900.480 / 3812.323 | 1081.823 / 1305.928 | 1006.647 / 1247.731 |
| Disabled p50 | 28.344 | 37.875 | 42.904 |

Cross-run measurements are descriptive, not matched across runners. Latest same-run enabled/disabled paired response delta p50/p95 963.253/1206.029 ms; enabled context p50 652.625 ms, ACK p50 366.145 ms, ingress-to-ACK p50/p95 1392.262/1727.561 ms. Latest same-database F3.4b direct feedback p50 89.879 → 59.168 ms, installed feedback 94.021 → 66.612 ms, basis body 231.513 → 186.063 ms, six pairs each. Prior F3.4a same-database basis body 786.943 → 210.656 ms. Retain 0076/0077; do not extend SQL repairs immediately for diminishing returns or claim an accepted latency budget. Residual ~1 s host response overhead remains a measured issue. Lower-level component probes overlap, not additive. Tight context 7605 → 1842 chars, 24 → 5 messages, preparation p50 16.120 → 16.164 ms, nine executes both; quality NOT RUN. Do not reduce default budget based on this alone.

Latest live approach (four complete pairs), p50/p95 response disabled 2253.592/3040.711 ms, enabled 3455.871/4117.041 ms; input tokens p50 267/305, output tokens 100/113. Contention: three of four observed HTTP-overlap pairs, idle p50/p95 1825.139/1968.638 ms, loaded 2233.148/4647.455 ms, matched delta p50/p95 264.510/2822.316 ms. Output lengths differ (81 vs 98 tokens p50), no causal contention conclusion. First-content unavailable (nonstreaming); small samples make p95 effectively maximum. Fixed loaded operations committed 6/6 but zero gateway-overlap pairs; actual concurrent owner path is not a real provider contention benchmark. No target-host quality/latency acceptance.

**Live Cognitive reliability: 0/4 committed.** Three InvalidCognitiveProposal, one ModelUnavailable; all four RETRY_WAIT before fixture cleanup. Watermark did not advance, correctly rejected. The artifact does not distinguish invalid JSON/schema from invalid evidence quotation/duplicate proposals; nor does it identify the cause of ModelUnavailable. Inspect [run_cognition/_checked](../src/persona_agent/cognitive_engine.py), [CognitiveDraft](../src/persona_agent/cognitive_contracts.py) and actual provider boundary; the current live test uses plain generate, not guaranteed structured decoding. Do not guess root cause or disable validation. This is observed failure of the small smoke model/workload, not proof all supported models fail. F2.6 live six review items (five delivered, one generated-invalidated), contract_passed true and behavioral_accepted null. Independent expression review required.

## 4. Confirmed story and gap reconciliation

Phase 2 canonical matrix: 25 stories, 12 I / 13 P / 0 M; 20 confirmed/mixed (11 I / 9 P), five proposed (1 I / 4 P). I/P/M are implementation classifications, not accepted criteria. All 124 canonical classifications unchanged. Reconcile with [matrix](user-story-implementation-matrix.md) and [acceptance checklist](mvp-acceptance-checklist.md). Relevant residuals below include original-core I stories with broader confirmed criteria still to verify; no proposed-only requirement is promoted.

| Stories / gaps | Bounded demonstrated capability | Residual confirmed work / evidence |
|---|---|---|
| 027–030, 032–033, 093 | Durable threads, focus/dormancy, exact turns, summaries/episodes, scoped facts/meanings/entities and patterns | Broader semantic retrieval/linking, nonadjacent context, natural generalization and correction; do not replace distinct tiers with summaries |
| 031, 092, 113; GAP-04/07/08/09/12 | Selective eligible topic/date/entity/meaning recall; explicit abstention, significance/feedback attention | Combined temporal/entity queries, uncertainty and knowledge gaps; fresh held-out selectivity and recall evidence; 113 confirmed core only |
| 034, 117/118 | Versioned correction and broad logical projection fences, exact learning controls | General owner reappraisal and unsupported source paths; applicable lifecycle policies/07B3; no claim of physical deletion |
| 035/036/037/106; GAP-01/05/06/10 | Watermarked source-linked reflection, bounded predictions and conditional intentions | Reliable actual model proposals, cross-range competing hypotheses and question resolution, revision/counterevidence/uncertainty, relevant follow-up fulfillment without self-corroboration or unapproved actions |
| 038/039/094; DEC-04 | Immediate reaction separate from mood and tentative user affect; exact correction, mismatch reappraisal | Broader affect recognition and context-appropriate expression, independent calibration; optional AffectSchema/subjective moments remain proposed decisions |
| 040, 082/086; GAP-03/13 | Independent Relationship state and exact feedback-backed reversible presentation adaptation | General error learning, owner-approved bounded adjustment, novel-case recurrence and rollback/effectiveness evidence |
| 041 | Conversation focus, Cognitive range eligibility and Task priority remain separate | Measured relevance and latency open; no global attention scalar |
| GAP-02 | Optional next-act prefetch not adopted | Remain deferred pending evidence, not an exit dependency |
| 107; GAP-20 | Bounded closed-range owner evidence review | Broader session and goal alignment review, periodic independent drift (later P6-F2/F4); missing feedback not negative feedback |

Proposed-only 042/043/044/045/095, APS and CRA refinements are not implicitly adopted by this review. Phase 6 drift, complete deletion, generalized procedure learning and multimodal deployment remain in their established phases, with prerequisite correction/consent controls where applicable.

## 5. Proposed residual sequence (operator review required)

These are proposed focused work packages, not new canonical story IDs, accepted thresholds or authorization to change policy. Prioritize actual capability over another round of query tuning:

1. **Cognitive live contract reliability.** First reproduce the exact failing bounded range using the same model/digest/settings and a selected target model. Capture source-free diagnostic categories (transport, parse, schema, evidence, duplicate, stale/lease) plus privately reviewed synthetic output if needed; preserve original rejected attempts and replay/failure fences. Test valid empty draft vs meaningful evidence-linked observation/hypothesis, malformed output, unsupported quotes, duplicate, correction during inference, restart. A committed empty proposal alone does not demonstrate useful reflection. Evaluate structured gateway use only if supported and justified; no automatic trust or extra mandatory foreground pass.
2. **Confirmed cognitive continuity and natural appraisal/retrieval.** Review existing proposal/intent/question owner contracts; implement bounded evidence-linked revision/revisit across ranges, correction and open-question resolution, then wider safe outcome recognition using existing interpretation and trusted references. Maintain separation of hypotheses, facts, emotions, goals and attention. Only expand owner-authorized evidence, never turn generic historical stamps or model text into admitted outcomes.
3. **Independent evaluation and generalization.** Existing F3.2 blind review gets frozen case file only, not author draft/observations; obtain independent adjudication. After tuning use a new unseen confirmation corpus, including trusted timezone and indirect/contextual/multilingual cases, unresolved ambiguity and mandatory corrections. Use current F2.6 synthetic review items and actual target-model full/auto Q02 scenario with two independent human reviewers (Q03/Q06). Measure recurrence and evidence-linked corrections, not engagement.
4. **Target-host performance and final sign-off.** Agree workload, model, hardware, sample size and budgets before acceptance; run paired default/learned context, idle/loaded including successful Cognitive commits, warm/cold, response/delivery and first-content only if supported. Investigate remaining SQL cost only where measured budget requires it; preserve every late check. Resolve applicable Phase 0–2 and Q01–Q08 criteria and privacy/consent/retention/revocation policy for deployment. No phase exit until confirmed residuals are resolved or explicitly accepted by the operator without weakening hard invariants.

Independent labels and target-host evidence may be gathered in parallel; no further architecture change automatically approved. F3.5 itself changes documentation/CI trigger only. Existing full contracts and live workflows rerun on candidate; no new tests or runtime paths are needed to repeat P2-08. Current baseline review remains evidence even if a future rerun differs; reconcile differences before acceptance.
