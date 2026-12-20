# C4 — Dialogue presentation and administration refinement

Baseline: merged PR #328, commit `3bb71e3f91271add688ddc70271f3707c2187f19`. Scope is the managed synthetic development profile and its observed dialogue, not a new architecture phase or formal acceptance closure.

## Implemented increment

- Model registry review opens in a native modal; exact owner preview, explicit confirmation, historical receipt and stale-revision rejection are unchanged. Keep the Overview mounted and refresh assignment editors at the existing registry reload boundary. Restore the initiating workload's focus and position after confirmation or discard. No implicit save.
- Turn and operation diagnostics show bounded historical dispatch metadata by joining the exact user/revision/profile/provider recorded at admission. Model tag, provider kind, workload, routing, configured timeout/thinking, context size, requested output limit and provider-reported input/output counts are distinct from duration and owner outcome. No current policy substituted for old evidence. Model tags and provider configuration fields are shown only to the unified local administrator holding both inspection and configuration delegates for the same user; standalone inspection remains redacted. Missing/legacy or unattributed dispatches remain unknown. No credentials, endpoints, raw responses, prompts or reasoning are exported. No new persistence or inference.
- Strengthen the existing Conversation-owned system prompt for speech-friendly default prose, short ordinary turns, one recommendation unless more detail is requested, avoiding boilerplate and inappropriate formatting, and progressive interactive guidance. Explicit detail and existing user preference exceptions remain supported. No second mandatory inference, hard truncation, new policy store, procedure state mutation, or automatic persona role change. This is a prompt-contract change, not proof of natural response quality.

## Verification

The historical dispatch regression edits the same registered profile after execution and checks the old tag/revision and settings remain unchanged. The registered summary/cognition owner fixture inspects each real operation's distinct model. Chromium coverage checks the native modal, scroll position, focus restoration and exact committed receipt. A conversation fixture checks that the default guidance reaches the existing single inference and that the previous recommendation remains in context.

Run on a disposable DB, not the managed persistent database:

```bash
pytest -q tests/test_admin_turns.py tests/test_p35_f3b_runtime_routing.py tests/test_phase1_conversation.py
(cd dashboard && npm test && npm run build)
```

Use the existing dedicated ADM Chromium CI workflow for browser acceptance.

For qualitative testing, use the existing comparison runner after stopping competing local runtime/model workloads. Configure the isolated environment as described in [model comparison](model-comparison.md). Substitute installed, compatible model tags and use the same thinking mode across compared cases:

```bash
scripts/compare-persona-models --models qwen2.5:7b,qwen3.5:9b --mode both --thinking default \
  --scenario scenarios/c4_speech_friendly_dialogue.json \
  --output-dir artifacts/c4-speech-friendly
```

The new [scenario](../scenarios/c4_speech_friendly_dialogue.json) reproduces the five reported everyday conversation turns and adds explicit full-recipe and stepwise follow-ups. Its review rubrics check brevity, continuity, factual capability boundaries, progressive disclosure and useful completeness when detail is requested. Review actual replies; do not score a canned response as proof of model quality or enforce a universal sentence cap. Compare same prompt and model settings before/after, noting load/queue effects. Speech synthesis/playback quality and streaming latency are separate gates.

## Remaining C4 acceptance

- Verify the updated dashboard, scroll behavior and historical dispatch attribution on the development machine.
- Verify summary and cognitive operations commit real results (not just process liveness or successful inference).
- Verify explicit Background departure and Foreground recovery.
- Review conversational quality and measure comparable actual model performance; independently review model capability claims and long-form exceptions.
- No migration or database reset is required by this increment. Existing migration 0159 remains required if not yet applied.

The changes do not close C4, enable new capabilities, approve any pending proposal, or advance Phase 4. Tests are added but require CI and development-machine execution.


## C4-R7 — conversational scope grounding

Baseline: merged PR #329, commit `5a87dc64d67cb39e250887ac64eb4ea97f84f509`. Development-host observation: after greeting and social exchange, the persona described itself as a coding-only specialist and declined “Give me a dinner idea?”, redirecting to coding. This fails the C4 everyday assistance criterion even though the replies were short. The actual configured role revision and model settings on that host still need confirmation.

The prior prompt included the technical identity key (`development-<UUID>` in the synthetic bootstrap) and display label (`Development persona`), while revision zero omitted the stable role block. These inputs are a plausible source of role over-inference, not proof of the model's internal cause.

- Keep technical identity in the host, not in Conversation model prompts. Treat the display label as quoted presentation metadata only; omit it in compact prompts. Explicitly render the existing `DEFAULT_ROLE` role and purpose at revision zero in ordinary dialogue and bounded recall paths.
- Specialization does not itself impose a topic ban. Follow the user's topic unless an approved role explicitly restricts it or host rules require a limitation. An earlier assistant self-description is not role authority.
- Preserve the exact approved role block, revision pins, stale-output checks, context budgets, current-input priority and host execution/authorization boundaries. The Conversation prompt does not install or grant a capability. No role revision, persona label, identity key, permission, data or schema is mutated. No second inference or topic classifier.
- Expand the existing synthetic dialogue scenario to fail unjustified off-topic refusals and require a subsequent correct technical topic switch. The comparison runner's isolated scenario and the managed development-host test are separate evidence; the managed host must use its real existing label, role revision and model configuration.

Regression tests exercise the actual existing model dispatch with development identity metadata at role revision zero, compact context, and an explicitly restricted approved role at ordinary and compact budgets. Fake replies establish the prompt contract and single dispatch only, not the quality of an LLM's response.

Run on a disposable migrated PostgreSQL database:

```bash
pytest -q tests/test_phase1_conversation.py tests/test_p35_f7c2b_persona_role.py tests/test_p35_f7c2b_role_contracts.py
```

After review and merge, restart the development runtime with the same model configuration and start a fresh conversation (do not reset the existing database). Verify revision zero or record any intentional approved role restrictions; repeat the full C4 scenario, compare latency under equivalent load and inspect actual replies. Retest the original dashboard/summary/cognition/lifecycle gates. **C4 remains open** until live qualitative and operational acceptance; this refinement is not a phase exit.


### C4-R7 bounded-context regression correction

Initial PR #330 CI (head `1deebd98425f5a8bd506d9c07231f49c8c93dbde`, Phase 0 run `50284956558`) passed shard 0 (2,526 passed; all three C4-R7 prompt/role regressions passed), acceptance-evidence, Phase 1 and ADM dashboard. Shard 1 failed exactly `test_mvp01f2_conversation_intelligence.py::test_bounded_context_without_premature_focus_or_history_leak` (2,154 passed). The expanded role/presentation prompt crowded out the persisted named-objective reference at the existing 2,200-character budget; the aggregate gate correctly failed.

For a recognized named reference, select the existing compact, role-grounded prompt before optional context assembly if the full prompt cannot leave the existing reference allocation available. Reuse the same deterministic recognizer and reference cap; the approved role block remains reserved and revision-fenced. Do not enlarge the budget, change source eligibility, bypass the lineage fence, mutate premature focus or weaken the failing assertion. Strengthen that same integration regression to require the default role and conversational scope as well as the resolved objective, current input, budget and previous focus. Ordinary roomy dialogue retains full C4-R7 guidance. Ambiguous/unresolved named references may use the compact presentation prompt under the same budget condition; they still cannot synthesize a source.

Re-run full CI on the corrected head; the single prior failure is not waived. Live behavior remains unverified.

## C4-R8 — Background inference reliability and recovery

See [the focused C4-R8 contract and live acceptance](c4-background-inference-reliability.md). C4 remains open.
