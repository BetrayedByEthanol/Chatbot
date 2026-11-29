# P2-F3.3 — Bounded adaptive processing and deferred recovery

Base main: `8d0de4b47c27d65ca9561700f6170cb0aef76368` (merged #159). Authority: v2.5.1 and adopted [PRED-ROADMAP-01 §6.2](predictive-user-modeling-refinement.md#62-relevance-gate-and-measured-acceptance-p2-f3). This is a conservative implementation candidate, not an adoption of the proposed general semantic processing/reflection architecture.

## 1. Executed baseline and limits

Both F3.2 [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46209650748) and [live CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46209650745) passed. Downloaded and inspected [artifact 15289673616](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46209650748/artifacts/15289673616), checked-out CI SHA `ef17ddc97665bb9d3961a9103a99ede4982d58d9`; case SHA-256 `2bad6e6a056d00583a019002858196097c22d9252f6da342fce8827de2371e20`; draft-label SHA-256 `5745696dec1aa711979fbfc9af2b0ea1d6570d89a4746c48a00cdb5e21f69322`.

| Metric | Baseline (author draft) |
|---|---:|
| Completed | 32/32 |
| Actual routes | 12 COMPARE_NOW / 13 SKIP / 5 DEFER / 2 NOT_VISITED |
| Immediate precision | 8/12 (66.7%) |
| Immediate recall | 8/14 (57.1%) |
| Missed immediate appraisals | 6/8 (75%), all SKIP |
| Unnecessary expectation retrieval | 1/17 (5.9%) |
| Irrelevant report-admission attempts | 3/17 |
| Deferred recovery | Not measured |

The misses R05–09 and R32 include first-person named outcomes with relative dates, indirect assertions about activity identity/completion, unresolved referents and German. Independent annotations remain unavailable. This patch is a provisional contract-first response to observed omissions, not independent gold-driven optimization. The four false-positive comparison decisions (duplicate, disabled, withdrawn, reset) already abstain; do not suppress required eligibility/deduplication checks merely to improve provisional precision.

## 2. Bounded changes

- [Activity language](../src/persona_agent/activity_report_language.py) adds conservative standalone first-person, named activity, explicitly relative-date completion/noncompletion grammar. Exact full match, bounded text and activity length, no compound/hypothetical/alternative clauses, no inferred activity aliases. Examples: "Yesterday I finished my violin rehearsal.", "I didn't finish my violin rehearsal today.", "I never got around to my violin rehearsal two days ago." The existing absolute-date parser and report assessment semantics remain intact.
- Relative calendar dates require the explicit host-provided timezone and its frozen local receipt date from the existing TemporalContext. No model extraction, location assumption or implicit UTC. Ingress uses the immutable receipt snapshot; foreground and leased Cognitive replay use the same local date. The existing validity/expiry rules and original UTC absolute-date convention remain; generalized timezone-aware lifecycle/forecast horizons are not introduced. Unknown timezone routes DEFER/TIMEZONE_UNKNOWN with no predictive lookup or dated binding. No retrospective timezone repair.
- "For later review: " followed by a supported report is an optional explicit user deferral expression (provisional grammar). Admit exact authenticated report at ingress, including prior expectation/forecast pin chosen before the event; foreground returns DEFER/USER_DEFERRED with no comparison lookup or subjective projection. Ingress still does its original bounded report-pinning SQL. Deferral is not a new job, authority grant, reminder or unsolicited follow-up. Unresolved ordinary language retains conservative SKIP/DEFER and ordinary conversation.
- [Learning control](../src/persona_agent/learning_control.py), [Cognition](../src/persona_agent/contextual_expectations.py), [prediction lifecycle](../src/persona_agent/prediction_lifecycle.py), and Conversation share the parser. New expectation evidence requires the exact immutable dated admission to match scoped source event, original receipt, normalized context, occasion and polarity, in the current reset generation, in addition to the existing predictive source and late fences. Generic pre-upgrade stamps cannot become dated evidence on reparse. No backfill or new schema; assessment_method remains dated_activity_reports.v1 (assessment unchanged). Cognitive range digest includes the original local receipt timestamp where present; in-flight work prepared under the old digest can require existing stale-work recovery. No new model call or classifier.
- Existing foreground prediction comparison, control, latest revision, duplicate/contradiction, projection and output fences are unchanged. Existing Cognitive watermark, default range scheduling, lease checks, reappraisal diagnostic and owner write savepoints handle later recovery. Recovery is a historical comparison/revision, not proof of timely expression, mood contribution or autonomous callback.

## 3. Verification and recovery horizon

[Regression and recovery tests](../tests/test_p2f33_adaptive_recovery.py) cover new named report forms, timezone boundary/absence, unknown/ambiguous/quoted/mixed/future inputs, exact ingress prior pins, positive and negative mismatch/expected reports, deferred source admission and replay into normal Cognitive processing; old generic admissions, disabled-at-receipt, reset and source withdrawal remain excluded. No new inference for skip/defer. Exact recovered comparisons link the original prior and outcome; a tentative Emotion diagnostic does not mutate mood or create a retrospective subjective output.

The isolated report runs ten synthetic cases: three eligible completed recovery windows (positive, setback, deferred absolute report), one eligible pending window, two inconclusive cases (unresolved reference, missing timezone), four ineligible cases (legacy generic, disabled, reset, withdrawn). These are fixture expectations, not measured results. Declared horizon: four delivered turns in one conversation, then the first default-policy leased range completes (three closed, retain one). The test invokes the existing scheduler/worker boundaries; not a wall-clock guarantee that automatic event dispatch has occurred. Records completed horizon, status, elapsed client wall time since original input, foreground and Cognitive call counts, comparison/diagnostic/projection counts. Denominator is eligible cases with completed horizon, pending/inconclusive/ineligible separate; no claim of an independently labeled recovery rate. No retroactive timely appraisal. Source/control changes and failures must fail closed.

CI re-executes the original frozen 32 F3.2 cases without changing inputs, labels or setup, and separately archives `p2-f33-recovery.json`. The original F3.2 fixture did not supply a receipt timezone; supported relative-date shapes may now defer but cannot be immediately compared in that workload. Do not claim that these cases have been recovered, or that recall necessarily improves on the original fixture. Fresh explicitly timezone-qualified probes establish the new bounded contract; later independently labeled confirmation must be unseen by runtime tuning. Source-free artifacts only.

Run on a freshly created empty disposable PostgreSQL database:

```bash
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/phase2recovery
export P2F33_REPORT=artifacts/p2-f33-recovery.json
python -m pytest -q tests/test_p2f33_adaptive_recovery.py::test_deferred_recovery_report
```

Regular contracts also execute the regression cases. CI and new artifacts are NOT RUN at authoring. Fixed gateways do not measure semantic model quality, actual inference latency or matched-host performance.

## 4. Remaining work and decisions

The relative-date/explicit deferral grammar and measurement horizon are provisional implementation choices, not calibrated policy. No source authorization widening, semantic generalization, inferred activity identity, model-authored report evidence, mandatory classifier, new timing schema, migration or scheduler. Context-dependent and multilingual outcome admission, natural ambiguity resolution and subsequent clarification-based learning remain open; do not silently infer them from current topic or translated model text. Independent labels and fresh confirmation are still needed before tuning or accepting thresholds. Recovery under actual automatic worker contention, provider latency, target-host paired performance and the F3.1 learned-approach outlier belong to F3.4; consolidated original Phase 2/Q acceptance and residual cognitive continuity remain F3.5. Preserve all canonical story statuses and deployment requirements.
