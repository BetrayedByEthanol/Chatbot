# P3.5-F3b — Owner-bound runtime model routing

**Status:** merged [#256](https://github.com/BetrayedByEthanol/Chatbot/pull/256) as `d803fa4e2db6e091c9c83f91cbf4342c6c03f4cb`. Exact corrected head `1fb843425da25aeff37e9d97ee81c9158f73461d` passed [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48499275088) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48499275186). See [F3c closure candidate](p35-f3c-validation-closure.md). Base `fff0157ac1899fd9ec55924e97c8f6edbf176c61` after #255. [F3a](p35-f3a-model-registry.md) · [Plan](phase3-5-plan.md) · [Stories](phase3-5-user-stories.md).

## Integration

[Runtime routing](../src/persona_agent/runtime_model_routing.py) provides an explicit trusted host injection marker, bound by the existing owner at inference time. The owner fixes scope, workload and causal reference. No client or model output chooses a workload or grants execution authority. Registry mode never silently falls back to an injected legacy model.

| Owner | Workload | Binding |
|---|---|---|
| Conversation | CONVERSATION | Pending turn, selection/application actor, conversation revision and applicable evidence fences |
| Summary | SHORT_SUMMARY / LONG_SUMMARY | Claimed summary operation and current source range |
| Cognition | COGNITIVE_REFLECTION | Claimed cognitive operation and current source range |
| Memory extraction | MEMORY_EXTRACTION | Current delivery claim and eligible source |
| Goal evaluation | GOAL_EVALUATION | Existing background READY admission and claimed operation |
| Semantic subgoal review | SEMANTIC_REVIEW | Current owner proposal and review input |
| Goal plan advice | STRATEGY_REVIEW | Current approved goal/strategy evidence |
| Procedure method advice | PROCEDURE_ADVICE | Current procedure and owner evidence |
| Research synthesis | RESEARCH | Claimed research operation, evidence and exact previously approved model |

Summary routing uses the actual assembled host prompt character count: above 12000 is LONG_SUMMARY, otherwise SHORT_SUMMARY. This threshold is a bounded implementation decision, not a measured token/context-window requirement. Combined intent/emotion enrichment within Conversation remains CONVERSATION; no mandatory extra inference is added. Optional Conversation enrichment is decided within the final admission transaction, after selecting the first policy-ordered capacity-eligible TEXT profile. The shared Ollama prompt builder counts all enrichment instructions. If the selected profile cannot support or fit the complete enriched prompt, the same admitted request uses ordinary text; it does not switch models solely for optional metadata. Proactive Goal-only evidence and its lineage are restored to the ordinary context when enrichment is skipped. Dispatch records count the actual message content sent and record the selected profile's optional enrichment decision. Explicit schema requests retain their structured contract. Method availability is checked against STRUCTURED-eligible candidates (and the exact approved model when required), independently of the first TEXT profile. Final schema budget, context, capacity, revision and owner checks remain at dispatch admission; required schema generation never downgrades to plain text. Embeddings and tool-development execution are not enabled by these bindings. Direct review/advice/research callers must explicitly inject the registry marker; no blanket enforcement across legacy evaluation scripts or unconverted hosts is asserted.

## Dispatch and concurrency

[Migration 0120](../migrations/0120_model_dispatch_admission.sql) and [model admission](../src/persona_agent/model_admission.py) implement durable scoped dispatch attribution and per-user/profile active-request admission across registry revisions. A short transaction serializes registry replacement and admission on the existing user identity row, evaluates current eligibility/capacity, rechecks owner authority/evidence and records ACTIVE or REJECTED. The transaction closes before transport. No DB lock is held during model generation.

The exact snapshot revision identifies the selected provider/profile/policy and historical settings; no model-name-only reconstruction. A changed registry revision before admission rejects the request. Already admitted IO cannot be recalled by a concurrent configuration change. The existing owner still fences late commits, cancellation, selection changes and recovery. No fallback after provider invocation. Eligible ordered fallback may select another profile before dispatch when capacity is unavailable; adaptive remains configured preference, not learned quality. Private runtime data cannot go to OpenAI under the current registry policy.

Profile limits count local ACTIVE requests, including admitted synthetic probes, per user/profile ID across revisions. This is supplementary to the existing Execution scheduler and resource pools; it does not reserve global GPU capacity, guarantee provider-side cancellation after transport timeout, or replace foreground priority. Probe capacity rejection returns unavailable for the selected probe profile. No automatic expiry of interrupted ACTIVE dispatches: a lost process may still have an in-flight request. Confirm cessation before operator release. F4 retains token/cost budgets and shared physical resource accounting.

Dispatch status SUCCEEDED means the gateway returned an accepted model reply, not necessarily that the owner committed it. Owner-result references are linked atomically in the existing write transaction where a durable response, summary, cognition, Memory candidate, Goal result/proposal, semantic review or research result exists. Read-only advice and invalid/abstained extraction do not invent committed results. Failed/rejected work cannot claim a committed owner result.

## Activation and inspection

Apply migration 0120 and provision eligible local profiles for the required workloads via the F3a local operator interface. Set `PERSONA_MODEL_ROUTING=registry` in the trusted service environment for the application host, summary inference worker, automatic cognition worker, Goal autonomy worker and Memory extraction worker. Unset or `legacy` preserves prior injection behavior. Configure all participating processes consistently; mixed-mode deployment does not enforce registry restrictions on legacy calls. F6 should coordinate deployment settings. Missing/disabled/narrowed private routes fail closed.

```sh
persona-model-admin plan --workload CONVERSATION --context-chars 12000 --output-tokens 512
persona inspect models --format json
persona trace --turn TURN_UUID --format json
persona trace --operation OPERATION_UUID --format json
persona-model-admin release-stopped --dispatch DISPATCH_UUID --confirmed-stopped
```

The last command is a local trusted operator action only, after independently verifying the request has stopped. It is not a generic administrative mutation or automatic timeout reaper. Inspection reports scoped active counts, bounded dispatch records, causal owner IDs and exact committed response profile attribution without returning private content or credential values.

## Verification and remaining gates

[Runtime integration tests](../tests/test_p35_f3b_runtime_routing.py) cover authenticated Conversation, distinct Summary/Cognition workloads, reviewed Memory extraction, Goal proposal and abstention, missing/disabled/narrowed/private-cloud route denial, registry revision changes, capacity/fallback and probe contention, interrupted dispatch release, historical attribution, and no retry after provider invocation. Existing owner and scheduler regression suites remain required. Phase 1 CI adds a real registered local Ollama Conversation smoke beside the F3a synthetic probe.

Local checkout DNS and PostgreSQL/Psycopg availability prevent executable verification in the implementation environment. The merged exact-head CI results are verified above, not a local rerun. F3c must audit remaining owner/evaluation call sites and add targeted registered-path coverage for semantic review, strategy/procedure advice and research synthesis, verify lifecycle/lease revocation races and admission recovery, and record authorized real OpenAI synthetic smoke evidence or an explicit local-only scope decision. F3 remains OPEN. No formal phase-exit, remote-admin, TDEV or F4 accounting acceptance is implied.
