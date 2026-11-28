# P2-F2.1 — Separate reaction, affect and mood

Candidate implementation on merged PR #151 (`24e5036`). US-038/039, PRED-05 foundation. No new architecture decision or phase acceptance.

- Emotion owns a typed appraisal decision: tentative direct user-affect cue, turn-local persona reaction and optional bounded mood contribution. Exact existing self-reports produce no lasting mood delta; explicit gratitude/helpfulness feedback retains the existing pilot contribution. The latter is not evidence of learned approach suitability.
- Preserve valence/arousal/engagement, baseline and eight-hour decay. Preserve four-hour user-affect expiry. Existing numeric confidence is an uncalibrated rule hint, not a probability.
- Migration 0071 records whether an appraisal contributed to mood; legacy applied rows preserve their historical contribution. `applied` and state version remain chronological appraisal admission/watermark, not a count of mood-changing events. Replay includes admitted zero-delta appraisals and preserves source order, expiry/correction and original legacy deltas.
- Current-turn reaction is a bounded host-authored presentation hint from authenticated current text; no new model call or durable reaction store. Current explicit affect supersedes the older estimate in context even before the existing event consumer runs. Historical context still uses existing fences; explicit preferences are rendered first. No emotion state becomes a fact, goal, instruction or permission.
- Mood context now considers all three independent axes for salience.
- Existing observer transaction, outbox, generation/scope behavior and replay remain unchanged. No new service, scheduler, retention class or learning control.
- Tests: direct self-report/reaction-only, feedback vs ambiguity, immediate context before worker, no stale reaction inheritance, historical reappraisal without invented contributions; adjusted prior mood tests to use actual mood-bearing feedback. Existing correction/expiry and concurrency tests retained.

## Verification and limits

Candidate only; PostgreSQL CI and real-model behavioral acceptance pending. No new calibrated classifier, numeric schema, broad affect correction parser or predictive surprise reappraisal; these are later review/implementation work. No approach learning or new real-user deployment authority. Existing generic feedback contribution is provisional; delivered-approach attribution belongs to P2-F2.3/4. Historical corrections continue to invalidate evidence without physical deletion. No canonical story status promotion.
