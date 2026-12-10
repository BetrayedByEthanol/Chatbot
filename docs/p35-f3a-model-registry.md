# P3.5-F3a — Model registry, eligibility and provider adapters

**Status:** merged #255; exact head `b92edf8f2b67258d96f2a2d6c3eb997f3d63c046` passed [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48409679380) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48409679340). See [F3b continuation](p35-f3b-runtime-routing.md). Base `267c05f565236992c5b5c5790274c6463da5dd33` after reviewed merge #254. [F2 closure](p35-f2-closure.md) · [Plan](phase3-5-plan.md) · [Stories](phase3-5-user-stories.md).

F3a establishes a working local operator configuration and synthetic probe path before migrating private production workloads. F3 is not closed. No existing injected runtime gateway has been silently switched to registry mode.

## Contracts and implemented functions

- [model_registry_contracts.py](../src/persona_agent/model_registry_contracts.py): ProviderConfig, CredentialRef, ModelProfile, RoutingPolicy, PersonaRestriction, RegistrySpec, RouteRequest and RoutePlan. Typed bounded immutable snapshots, explicit workload/capability/data allowlists, fixed/ordered fallback/ordered adaptive/disabled policies. Adaptive currently means deterministic configured preference, not learned quality. A persona restriction can only remove eligible profiles, never add or reorder them. Missing policy is unavailable. Unsupported embedding capability/workload is denied.
- [model_registry.py](../src/persona_agent/model_registry.py): replace_registry, read_registry, inspect_models, plan_current_route. User-shared policy and instance-specific narrowing, no global cross-user data or credentials. One version identifies the complete provider/profile/policy snapshot; (user_id, registry_revision, profile_id) identifies historical profile settings. Atomic optimistic replacement and exact request-id replay, immutable history through the owner API, scoped event/outbox receipt. Current selected mode is not needed for configuration/inspection. Foreign instance restrictions deny. No generic inspection/admin bearer becomes a writer.
- [Migration 0119](../migrations/0119_model_registry.sql): authoritative PostgreSQL revision journal. Retired credential references cannot be re-enabled by a later replacement. Rotation requires a new reference; if another enabled provider still uses the old reference it is still current, not silently revoked. Revision and audit history contain references only, not key values.
- [registered_model_gateway.py](../src/persona_agent/registered_model_gateway.py): registered Ollama adapter reuses existing gateway with configured context/output caps and no-redirect/no-proxy transport. Official OpenAI Chat Completions HTTPS origin, text and strict object-schema request support, bounded response, normalized source-free errors, no tools or automatic retry. `store=false` is a request setting, not a provider zero-retention guarantee. Owner schema validation remains necessary. The current [OpenAI Chat Completions API reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) describes the request fields. Not all model/schema combinations support strict structured outputs; explicit probe/validation is required.
- [model_probe.py](../src/persona_agent/model_probe.py): explicitly authorized fixed synthetic text or schema probe by profile or workload. Recheck exact registry revision at short admission transaction before transport; no DB locks during network IO. A concurrent revocation after admission cannot recall an already admitted network request. No fallback after transport, even on failure. Probe result is connectivity/schema evidence, not quality measurement, goal completion, capability execution or provider-health guarantee.
- [model_admin_cli.py](../src/persona_agent/model_admin_cli.py): trusted local operator show/replace/plan/probe commands. [developer CLI](../src/persona_agent/developer_cli.py) exposes guarded metadata-only models and schema health. No raw key in SQL, argv, config, prompts, inspection or exception prose.

## Local provisioning

Use the trusted local OS account/service manager. Do not expose the database DSN or provisioning command to untrusted clients. Configure confidential environment variables PERSONA_MODEL_ADMIN_DSN, PERSONA_MODEL_ADMIN_USER_ID, PERSONA_MODEL_ADMIN_INSTANCE_ID. User and instance are verified against PostgreSQL. This is the explicitly local operator boundary, not the future F5 remote/admin session mutation API.

```sh
persona-model-admin show
persona-model-admin replace < model-registry-command.json
persona-model-admin plan --workload CONVERSATION --context-chars 12000 --output-tokens 512
persona-model-admin plan --workload TOOL_DEVELOPMENT --data-class SYNTHETIC --context-chars 500 --output-tokens 64
persona-model-admin probe --workload CONVERSATION
persona-model-admin probe --profile PROFILE_UUID --structured
persona inspect models --format json
```

The replacement document is a ReplaceRegistry: instance_id, unique request_id, expected_revision (0 initially) and spec. The spec has providers, profiles, policies, optional restrictions, and revoked_credentials. See the [contract fixture](../tests/test_p35_f3a_model_contracts.py) for a complete example. A rejected stale update must be reloaded and reviewed before retrying. Replaying a historical receipt does not reactivate its settings.

For an OpenAI provider set credential.credential_id to a new UUID, then provision the actual key through the protected service environment named `PERSONA_MODEL_KEY_<USER_UUID_HEX_UPPER>_<CREDENTIAL_UUID_HEX_UPPER>` (no hyphens). Do not put keys in JSON, shell command arguments, code, Git or logs. Resolve from the process environment only; rotation requires a new reference and securely provisioned environment. Revocation is monotonic inside this registry; separately revoke the real key at the provider and remove old host secrets. Actual secret store/remote transport integration remains F5/F6 work. Current credential availability is not inferred from metadata.

Initial approved endpoints: `http://127.0.0.1:11434`, `http://[::1]:11434`, and `https://api.openai.com/v1`. No arbitrary cloud URL, embedded credentials, query, redirect or environment proxy. Existing direct legacy Ollama injection remains unchanged; additional local deployment origins require reviewed trusted host allowlists. Cloud profiles in F3a must be SYNTHETIC-only. Registering a TOOL_DEVELOPMENT/CODE_REVIEW profile does not authorize TDEV or sending private chat/code. Explicit synthetic probes may incur provider charges; no live cloud probe is automatic.

## Example assignment

| Profile | Provider | Allowed workload | Data |
|---|---|---|---|
| primary | local Ollama | CONVERSATION | PRIVATE/SYNTHETIC |
| long-summary | local Ollama | LONG_SUMMARY | PRIVATE/SYNTHETIC |
| developer | OpenAI API | TOOL_DEVELOPMENT, CODE_REVIEW | SYNTHETIC only |

Model identifiers are operator-selected, not hardcoded model recommendations. A configured profile context bound is characters, not a verified context-window token limit. Output token cap is a provider request constraint, not usage accounting. max_concurrent is configured metadata only until runtime admission is integrated.

## Verification and continuation

[Pure contract tests](../tests/test_p35_f3a_model_contracts.py), [fake transport tests](../tests/test_p35_f3a_registered_gateway.py), [PostgreSQL owner/probe tests](../tests/test_p35_f3a_model_registry.py) cover typed validation, cross-scope denial, revision/idempotency and rotation, narrowing, disallowed workload, private cloud denial, credential isolation and redaction, pre-dispatch revocation, no fallback after invocation. Phase 1 CI includes an explicit isolated registered Ollama synthetic smoke using the existing small local test model. No real OpenAI credential is required by CI. Local repository clone DNS and missing PostgreSQL/Psycopg block full local execution; exact-head executable evidence is recorded above.

F3b: bind trusted workload/scope at actual Conversation, Summary, Cognition, memory extraction, semantic and goal/procedure/research inference call sites; preserve deterministic routes and optional capability detection. Registry opt-in must fail closed instead of silently reverting to legacy. Record provider/profile/policy revision and causal turn/operation attribution at dispatch; recheck current owner/lifecycle/lease/permission gates, use existing Execution admission and enforce concurrent profile limits without holding DB locks over inference. Handle disabled/stale/unavailable safely; no automatic private cloud disclosure. Validate local integration with exact-head tests. F3 closure requires reviewed runtime integration, authorized real cloud smoke (or explicit local-only acceptance), and no P0 safety regressions. F4 retains usage/cost and reservation accounting. Do not promote US-152–154 or formal E4/E7 acceptance from this candidate alone.
