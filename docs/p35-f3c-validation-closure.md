# P3.5-F3c — Integrated validation and bounded F3 closure

10 December 2026. **Status:** implementation and closure candidate; exact-head CI and reviewed merge pending. **Cloud-live:** BLOCKED (no authorized real credential or explicit local-only scope decision available). [F3a](p35-f3a-model-registry.md) · [F3b](p35-f3b-runtime-routing.md) · [Plan](phase3-5-plan.md) · [Stories](phase3-5-user-stories.md).

## 1. Verified merged baseline

| Slice | Merged | Exact tested head | Workflows |
|---|---|---|---|
| F3a | [#255](https://github.com/BetrayedByEthanol/Chatbot/pull/255), fff0157 | `b92edf8f2b67258d96f2a2d6c3eb997f3d63c046` | [Phase 0 PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48409679380), [Phase 1 PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48409679340) |
| F3b | [#256](https://github.com/BetrayedByEthanol/Chatbot/pull/256), d803fa4 | `1fb843425da25aeff37e9d97ee81c9158f73461d` | [Phase 0 PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48499275088), [Phase 1 PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48499275186) |
| F3c | Candidate from d803fa4 | Pending | Exact candidate head must pass both workflows |

F3b includes all three review corrections: count actual enriched prompt, select capacity-eligible TEXT route before optional enrichment, and use STRUCTURED-eligible matching-model candidates for required schema availability. The Phase 1 workflow contains the registered Ollama synthetic probe and registered Conversation smoke. These prior successful workflows are evidence for their exact heads, not a pass for F3c.

## 2. Targeted call-site audit

Reviewed persistent owner boundaries and relevant host/evaluation entrypoints at `d803fa4e2db6e091c9c83f91cbf4342c6c03f4cb`. This is a targeted source audit, not a proof of every potential Python call graph or every external caller.

| Inference path | Registry boundary / retained behavior |
|---|---|
| [Application host](../src/persona_agent/application_host.py), [Conversation](../src/persona_agent/conversation.py), [orchestrator](../src/persona_agent/response_orchestrator.py) | Explicit registry host mode; bind pending turn; deterministic responses unchanged; combined intent/affect/Goal enrichment remains CONVERSATION |
| [Summary](../src/persona_agent/summary_memory.py) and [worker](../src/persona_agent/summary_inference_worker.py) | Owner-defined short/long workload and current claimed job |
| [Cognition](../src/persona_agent/cognitive_engine.py), [automatic cognition](../src/persona_agent/automatic_cognition.py) | Current claimed range and owner evidence; optional schema contract |
| [Reviewed Memory extraction](../src/persona_agent/memory_model_extraction.py) | Current delivery/source; candidate remains reviewed, not trusted fact |
| [Goal evaluation](../src/persona_agent/goal_autonomy.py), [worker](../src/persona_agent/goal_autonomy_worker.py) | Current claimed operation, existing Background admission, proposal or abstention |
| [Semantic subgoal review](../src/persona_agent/goal_semantic_review.py) | Current proposal and exact owner evidence, SEMANTIC_REVIEW |
| [Goal plan advice](../src/persona_agent/goal_plan_advice.py) | Current planning snapshot, STRATEGY_REVIEW; read-only advice |
| [Procedure method advice](../src/persona_agent/procedure_method_advice.py) | Current revision/evidence, PROCEDURE_ADVICE; no execution permission |
| [Research synthesis](../src/persona_agent/research_synthesis.py) | Current claim, exact previously approved model and required structured output |
| [Acceptance host](../src/persona_agent/acceptance_host.py), [behavioral evaluation](../src/persona_agent/behavioral_evaluation.py), [semantic adaptive evaluation](../src/persona_agent/semantic_adaptive_evaluation.py), [terminal harness](../scripts/terminal_review_harness.py), [E2E harness](../scripts/persona_e2e.py) | Explicit legacy/synthetic evaluation injection; not a persistent service deployment contract. Do not treat this as registry enforcement on arbitrary callers |

Production entrypoints listed in F3b accept `PERSONA_MODEL_ROUTING=registry`; direct review/advice/research integrations require explicit RegistryRuntime injection by trusted callers. No universal enforcement against arbitrary Python injection or a mixed legacy deployment. F6 must coordinate service configuration. Embeddings, separate intent/emotion analysis calls, independent tool selection/development/code-review execution, broader endpoints, and real private cloud inference are not enabled by this checkpoint. Existing benchmark paths do not acquire persona execution authority.

## 3. F3c correction and regression scope

[Runtime admission](../src/persona_agent/runtime_model_routing.py) previously checked current conversation revision, preference/history/raw sources and the selected generation, but not all Procedure and predictive pins already checked at owner commit. The admission guard now locks implicated conversations in stable UUID order, checks the exact Procedure run revision and linked dialogue revision, reuses the existing approach/subjective/predictive owner fences in the established owner-before-Memory order, and rechecks selection/application authority at the end of the short transaction. No new owner writes, extra inference, new scheduler or migration. The existing final owner commit checks still apply.

[New integration regressions](../tests/test_p35_f3c_integration.py) exercise:
- Semantic review accepted/deferred and idempotent replay with one registered dispatch and exact review receipt attribution.
- Strategy and Procedure advice using their actual workload profiles; no owner review write or execution grant; stale method result discarded after revision changes.
- Stale Procedure run or linked dialogue and withdrawn predictive authority before transport; no admitted dispatch.
- Selection change or application-session revocation before dispatch and before result commit.
- Summary cancellation before invocation and during admitted inference, and expired claim after binding; no summary or watermark advancement.
- OpenAI registered adapter through fake HTTP, both text and schema: exact synthetic request, credential revocation during admitted IO and denial on subsequent call.
- Conservative stopped-dispatch reconciliation rejects a delayed local completion; no owner commit.
- Configuration replacement during inference preserves the exact historical profile revision for the committed response; fresh connections route new input to the new revision.

The required structured Research fallback and wrong-model/disabled/narrowed/output-budget negative cases remain in [research integration tests](../tests/test_research_synthesis.py). Existing F3a/b tests cover revision CAS/replay, endpoint/credential policy, private cloud denial, capacity contention, source-busy and interrupted dispatch recovery. Real local smoke remains in Phase 1. F3c executable tests are authored, not locally run: repository network resolution and PostgreSQL/Psycopg unavailable in the implementation environment. No claim of exact-head F3c pass.

## 4. Provider verification runbook (operator-only)

Local Ollama evidence is the existing isolated CI probe and actual Conversation response; target-host measurements remain F7. The OpenAI HTTP adapter has fake-provider evidence only, not a real API response.

Do not add real keys to Git, prompts, command arguments, registry JSON, CI logs or diagnostic artifacts. The trusted local operator must provision the actual key through the protected service environment using the F3a user/credential-scoped reference. Use an enabled SYNTHETIC-only profile with a supported model and declared TEXT/STRUCTURED capabilities. Select that exact profile for real verification so a workload fallback cannot accidentally prove only a local provider.

```sh
persona-model-admin plan --workload TOOL_DEVELOPMENT --data-class PRIVATE --context-chars 500 --output-tokens 64
persona-model-admin probe --profile APPROVED_OPENAI_PROFILE_UUID
persona-model-admin probe --profile APPROVED_OPENAI_PROFILE_UUID --structured
persona inspect models --format json
```

The first command must not select the cloud profile; in a cloud-only tool-development policy it should return unavailable. The two explicit probe commands use constant synthetic inputs, may incur charges, and require the operator's authorization. Probe text connectivity and schema success separately. Capture only scope-authorized sanitized result identifiers, registry revision, profile, capability, outcome, duration and corresponding model dispatch/started/finished audit references. Redact private identifiers when sharing externally. A successful probe is not permission to send private data, create tools, or execute code. A failed, skipped or missing probe is not cloud-live evidence. Revoking a local registry reference is not provider-side key revocation.

No authorized real key is available to this implementation turn and no live OpenAI request was attempted. The cloud-live gate stays BLOCKED. The operator may either perform these checks or explicitly accept local-only scope. An instruction to implement F3c is not assumed to be acceptance of a local-only deployment or authorization to use an unknown API key.

## 5. Bounded closure ledger

| Supplemental story | Bounded implementation | Outstanding evidence / limit |
|---|---|---|
| 152 — Providers and credentials | Registered local/official cloud adapter, opaque environment references, versioned rotation/revocation, bounded probe, fake HTTP and prior local smoke | Real OpenAI smoke BLOCKED; host secret deletion/provider-side revocation operator-owned |
| 153 — Workload profiles | Versioned profile allowlists, local workload separation, per-user/profile local request cap, private cloud denied | F3c exact-head CI; no global physical resource budget or unsupported tool-development authority |
| 154 — Versioned routing | Current admission/revision, owner-bound dispatch, deterministic policies, optional enrichment vs required schema, historical attribution and conservative recovery | F3c exact-head CI; adaptive quality and actual usage/accounting deferred; mixed legacy mode not enforced |

Review and merge after exact-head Phase 0/1 CI passes. At that point the bounded local implementation can be closed for continuation only with the explicit outstanding scope decision (authorized real cloud verification or operator-approved local-only scope); record the actual tested head and evidence in the next reconciliation. F4 accounting contracts can be prepared without granting cloud or deployment authority. Formal E4/E7 remain independent, including the cloud-live blocker absent real evidence, target-host resource/latency acceptance and coordinated host rollout. No P4 expansion or formal Phase 3.5 exit is approved here. No canonical story inventory change. Do not reopen F3 for every future provider or workload capability.

## F7b continuation

[F7b operator verification workflow](p35-f7b-provider-verification.md) operationalizes this runbook using an isolated empty database, exact approval, bounded synthetic calls and local reference revocation, or a separately approved local-only decision. Cloud-live remains BLOCKED without actual operator evidence or reviewed scope decision. No private cloud authorization or provider-side key revocation is implied.
