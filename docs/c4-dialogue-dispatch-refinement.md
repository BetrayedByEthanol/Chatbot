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
