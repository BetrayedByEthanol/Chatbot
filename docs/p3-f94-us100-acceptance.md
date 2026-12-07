# P3-F9.4 — Consolidated US-100 acceptance

7 December 2026. **Bounded technical acceptance review and final targeted regression candidate; not formal phase acceptance.** Baseline merged #230 main `7a39fa2766496f91c7ec79fc6c1abb6ff6c387c1`, tree `b70c7d8f4aa3067117b3fa0d055e5e720775e2b5`, identical to tested head `fbb3a239e1da6e7813cdc930160413c2d757c786`.

## 1. Original requirements and disposition

Reopened project `persona_v2_5_1_reconciled_master_backlog.md`, PPA-US-100 (Confirmed P0, Procedure Manager + Conversation): repeat, skip, go back or stop a guided procedure at the user's pace. Architecture v2.5.1 §§18.3–18.4/21.4 separate explanation from execution, delivered from generated, and pinned parameterized/adaptive methods from unapproved rewrites. C07: 50-turn step-by-step procedure with interruptions, durable step/explanation distinction, no false completion or forgotten parameter. R15 remains independent evidence gate. Original criteria unchanged.

| Criterion | Merged evidence | Disposition |
|---|---|---|
| C1. An active ProcedureRun tracks awaiting-user state and resumes using stored parameters and the correct step after a long pause. | P3-04 parameterized run/revision pinning, F7.4a 50-turn interrupted blocked run, F9.2 separate read-only navigation projection and durable review across six unrelated turns/new session/publication, F9.3 branch and all-confirmed boundaries. | Bounded core verified; residual stale branch-currentness candidate and combined C07 regression pending. |
| C2. User commands to repeat, skip, back or cancel are validated, recorded and change run state without rewriting the pinned template. | Existing typed pause/resume/cancel and optional INCLUDE/SKIP owner events; F9.2 migration 0106 independently versioned acknowledged navigation history, source fences, competing delivery CAS/replay; F9.3 review at boundary and exact earlier confirmed USER correction. | Bounded technical PASS for supported explicit routes; required skip refused, optional choice separately approved, no reexecution via review. Final branch-currentness checks pending. |
| C3. Instructed, attempted, user-reported and independently verified completion remain separate evidence states. | Existing owner event state, F9.2 delivery-only first instruction and no report from review; F9.3 exact correction and `ProcedureRunStepView.independently_verified` trusted reconciled AGENT result; existing real P2 worker tests verify positive flag and withdrawal/correction. | Bounded technical PASS. User confirmation is not independent verification. P2 operation result verification is not proof of arbitrary external outcome or Task/Goal achievement. |

**Classification:** retain P until the F9.4 candidate is verified. The central implementation is substantially complete, and promotion to I (implemented core, not formal acceptance) is recommended at F10.1 if candidate CI passes and no material regression appears. No speculative F9.5. Independent evidence and architecture-wide phase exit remain separate.

## 2. Exact CI evidence

| Increment | Tested head / merge | Phase 0 PostgreSQL | Phase 1 |
|---|---|---|---|
| F9.1 #228 (docs) | `703d124` / `8a0a2a8` | [47869668556](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47869668556) SUCCESS, recorded in F9.2 | No separate Phase 1 result asserted |
| F9.2 initial #229 | `acc1d4e`, superseded | [47881872501](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47881872501) job 146848476715: 1 failed / 3,758 passed / 12 skipped / 1 warning; wrong exception expectation for Conversation response invalidation | Not used as acceptance |
| F9.2 corrected #229 | `472120f7bb08c3976617fae9180d4d3f7009c084` / `00e1361` | [47894756943](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47894756943) job 146894188189: **3,759 passed / 12 skipped / 1 warning**, 2784.85s | [47894756959](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47894756959) SUCCESS |
| F9.3 #230 | `fbb3a239e1da6e7813cdc930160413c2d757c786` / `7a39fa2` | [47916759055](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47916759055) job 146968651535: **3,774 passed / 12 skipped / 1 warning**, 2273.33s | [47916759083](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47916759083) job 146968651404 SUCCESS |

Corrected F9.2 test requires exact InvalidatedResponse, GENERATED response, no step/navigation progress and fresh named recovery. F9.3 +15 passing cases; existing P2 tests strengthened. Both successful heads run six isolated P2 probes, five no-driver contract tests and no-driver suite (F9.2 1,538 passed / 581 skipped / 1 warning; F9.3 1,538 passed / 582 skipped / 1 warning). Skip list: three optional NumPy cases, seven opt-in P2 cases, two F7.5c research cases. No F9.2/3 skips. Phase 1 qwen2.5:0.5b live integration is not a real-model C07 evaluation. Evidence is verified workflow metadata/logs, not separate merge-SHA execution or per-case JUnit audit.

## 3. F9.1 gap reconciliation

| Gap | Status and owner/test trace |
|---|---|
| N1 durable navigation | Verified bounded core. [procedure_navigation](../src/persona_agent/procedure_navigation.py), migration 0106 and [F9.2 tests](../tests/test_p3_f92_durable_navigation.py); delivered review/execute positions separate; no execution version bump on review. |
| N2 source-current recovery | Verified bounded core. F9.2 exact focused link, adjacent response, review anchor and late Memory fence; invalidated delivery, stale review, competing offers, explicit named recovery. |
| N3 branch/end boundaries | F9.3 [tests](../tests/test_p3_f93_navigation_boundaries.py) verify pending/SKIP/INCLUDE and all-confirmed review. Residual N3a below. |
| N4 confirmed-step correction | Verified active/NEEDS_REVIEW USER route; exact delivered review head, distinct confirmation, latest event and source fences; branch prefix invalidation, no mutation of other step records. Typed terminal/AGENT correction policy unchanged. |
| N5 recovery/verification projection | F9.2 explicit disposition, F9.3 [run owner](../src/persona_agent/procedure_run_state.py) and [P2 tests](../tests/test_phase3_agent_operations.py) verify current trusted result, false on withdrawal/correction. Residual N3a affects recovery label. |

### Residual N3a — withdrawn optional choice at execution boundary

Static inspection of merged F9.3: `read_procedure_navigation` only uses `run_base` and raw step status; `workflow_run_base_current` intentionally excludes runtime choice currentness. A withdrawn SKIP or confirmed INCLUDE can leave no unresolved step, yielding NO_REMAINING_STEP and normal all-selected-confirmed guidance even though `workflow_runtime_branch_state` requires reassessment. An untouched stale INCLUDE may expose instruction text at generation even though the delivery owner rejects binding. This is a presentation/recovery inconsistency, not demonstrated unauthorized execution or completion.

F9.4 narrowly corrects the projection and guidance: when the unresolved step is the optional step or none remains, a stale choice requires fresh branch decision rather than completion/instruction. Prefix repair retains priority. Current review selection excludes optional steps without current INCLUDE, never exposes stale optional instructions. Existing explicit branch owner, prefix evidence and delivery gates unchanged. No migration or added execution authority. No claim of executed pre-fix reproduction.

## 4. F9.4 integrated candidate

[New PostgreSQL regression file](../tests/test_p3_f94_us100_acceptance.py): one parameterized C07 text scenario and three branch-withdrawal cases. All use real owner commands, persisted PostgreSQL and actual acknowledgment API, synthetic testimony and deterministic stub for unrelated conversation. C07 pins hostname and 47-day parameter, distinguishes GENERATED/INSTRUCTED/ATTEMPTED/USER_REPORTED_DONE/USER_CONFIRMED, reviews previous step, holds an undelivered repeat through 50 intervening unrelated user/reply turns, rejects late binding, publishes a newer definition, opens fresh conversation/connection, recovers exact rendered review, refuses completion from review, explicitly corrects and repairs earlier evidence, pauses/resumes and cancels while retaining step facts. No operation dispatched. Branch cases: stale SKIP, untouched INCLUDE, confirmed INCLUDE; project BRANCH_DECISION, withhold optional instruction and normal finish language, preserve read-only prefix review, renew exact choice through owner, return correct next interaction.

These four tests are NOT RUN at authoring. Full CI required, including existing F9.2/3 and P2. This is fresh-connection/session recovery, not an actual process crash/restart drill or a 24-hour wall-clock wait. Existing Phase 1 restart evidence is generic, not this exact scenario. No real device/TTS interruption or independent C07 reviewer. No new runtime tests executed locally; no formal acceptance based on a test's presence.

## 5. Continue, do not redesign

Confirmed Phase 3 **12 I / 4 P / 0 M**, proposed-only **0 I / 1 P / 3 M**; canonical 124 **50 I / 59 P / 15 M**; confirmed/mixed 92 **47 I / 39 P / 6 M**. No classification or checkbox changed in candidate. Verify F9.4 exact head, and if green reconcile US-100 I at **F10.1 — US-057 recurring Goal metric and evidence contract review**. Reopen original US-057 criterion and existing recurrence/evidence owner implementation; no assumed new architecture. Fix only actual F9.4 regression if CI fails. Independent behavioral/device/target-host and F8 G3b/c/G4/G5 remain open; US-047/058 remain P. Phase 2 formal exit BLOCKED (R1.4d.5a deferred, dependent 5b/R1.5 outstanding); Phase 3 formal exit OPEN with unmet prerequisite; A/B/Q/D and other prior gates unchanged. No deployment approval or architecture amendment.

## Final evidence reconciliation — F10.1 (7 December 2026)

Merged #231 main `0f163cab7b6861bb66c571639b43ddef88ad2a40`, identical tree to tested head `9508db96aa1330377b85028575eec1b0db21f9c9`. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47925635802) SUCCESS job 147000112733, 3,778 passed / 12 skipped / 1 warning (2214.89s), all four new cases accounted for. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47925636183) initial model-request timeout in MVP00A after successful four-turn real live integration; retry job 147029656981 SUCCESS with no source/timeout changes. Root cause of timeout not established. US-100 P→I (implemented core); independent behavioral/device/target-host acceptance unchanged. See [P3-F10.1 recurring metric/evidence contract review](p3-f101-recurring-evidence-contract.md). Historical candidate status above retained as authoring-time evidence.
