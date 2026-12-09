# P3.5-F2a — Developer CLI, scoped state projections and live diagnostic tail

9 December 2026. **Status:** merged in [PR #252](https://github.com/BetrayedByEthanol/Chatbot/pull/252), main merge `16a0139d48db169ac9f79bf2fc3ab55926861f8c`. Both Phase 0 and Phase 1 workflows passed on tested head `743272577c155e97e6444e343827be4914ee9d41`. This remains the historical F2a scope; [F2b continuation](p35-f2b-private-diagnostics.md) adds private projections and deeper diagnostics. Formal F2 acceptance remains open. Base main `dc35173004614b0305b290ea0e91585c467d407f` (merged #251). [F1 closure](p35-f1-closure.md) is owner-approved. [Plan](phase3-5-plan.md) · [Supplemental stories 147–150](phase3-5-user-stories.md).

## Scope and implementation review

Reused existing [F1 inspection guard](../src/persona_agent/inspection.py), [consent](../src/persona_agent/inspection_consent.py), [diagnostic buffer](../src/persona_agent/diagnostics.py), [collection](../src/persona_agent/diagnostic_collection.py), [Conversation owner traces](../src/persona_agent/observability.py), persisted owner schemas and local authenticated [application host](../src/persona_agent/application_host.py). No separate runtime, database, HTTP service, synthetic execution actor or generic SQL client. The existing [terminal evaluation harness](terminal-review-harnesses.md) remains disposable, separate from persistent application data. No replay or destructive operation has been added to the CLI.

- [developer_cli.py](../src/persona_agent/developer_cli.py): installed `persona` entry point using stdlib argparse, typed identifiers, fixed commands, bounded text/JSON output from the same mapping, sanitized errors and exit codes. Operator supplies local confidential DSN, scoped bearer and instance; no bearer or DSN command-line argument, no SQL execution in CLI. This is a trusted local operator process, **not** a security sandbox for someone with database credentials. Do not give untrusted clients DSN access; F6 transport/auth boundary remains required.
- [inspection_views.py](../src/persona_agent/inspection_views.py): fixed scoped read models, not new domain ownership. Each read reauthenticates and records audit in F1's short transaction, without activation or persona work. Keyset pages up to 200 rows for fixed state views, separate bounded nested details, explicit stored-vs-current semantics. No labels, titles, user/assistant text, arbitrary model IDs, instructions, result/checkpoint refs or worker errors. Metadata itself is private to the authorized scope. Read access is not a grant to execute or approve.
- [observability.py](../src/persona_agent/observability.py): extract shared Conversation-owned turn trace query, preserve existing actor-based public signature and repeatable-read contract; F2 guard supplies exact instance scope, never mints TrustedActor. Turn trace exposes durable output-ready/delivery measurements, bounded event/outbox metadata, recorded context lineage, response revision, overlapping cognitive job ranges and available collected diagnostics. Range overlap is not causation. Operation trace exposes status, priority, attempts, claim/lease/generation/epoch, effect state, dependencies, checkpoint metadata and associated events. Multi-query F2 traces are current reads under short F1 authorization, not a historical snapshot/replay; state may change between queries.
- [0114](../migrations/0114_diagnostic_tail.sql): per-scope monotonic collection sequence and high watermark, backfills retained rows by recorded time. Shared tail advances through bounded collection-order pages; filters apply after scan to distinguish filtered from missing records. Expired/evicted collected positions are counted; producer-side loss before collection is unknown to the scoped reader. No global sequence or global activity count exposure. Cursor is a scope-relative offset, keep it with the instance; higher-than-current cursor fails explicitly, reset after restoring a different database. Collection order is not event-time order.
- [0115](../migrations/0115_conversation_diagnostic_measurements.sql): strict typed route and bounded numeric timing/size fields. [Response orchestrator](../src/persona_agent/response_orchestrator.py) observes the actual dispatched route (including adjacent entity clarification), not a claim that inference ran. [Conversation](../src/persona_agent/conversation.py) records actual context-preparation wall duration, gateway-method call duration/outcome and count/character size of messages passed to it, deterministic reply branches that skip inference, response commit and stale historical retry. No provider token estimate, first-token measurement or hidden reasoning. Counts exclude provider-side augmentation; a gateway-call duration is not pure provider compute time. Missing/uninstrumented phases stay unknown. Application uses the same server-generated trace/turn/scope. No new model call or changed route/owner outcome.
- [diagnostic_maintenance.py](../src/persona_agent/diagnostic_maintenance.py): optional host-owned collection thread for one explicitly configured trusted user/instance scope. Separate short database connections, bounded collection, periodic scoped retention maintenance, rate-limited sanitized failure notice, best-effort bounded shutdown. No DB/file/network I/O in foreground diagnostic emission, no new scheduler/worker claim. Default off; other producer processes and scope wiring remain F2/F6 work. Thread is not a promise of lossless telemetry or full drain at shutdown.

## Install and use

Install the existing runtime package (no additional CLI libraries):

```sh
python -m pip install -e .
persona --help
```

Apply existing ordered migrations including 0114/0115 using the deployment's normal migration process. **Never** point the disposable terminal review harness or test suite at the persistent application database. The CLI has no migration/reset/seed operation.

Provision a metadata-only inspection credential via the existing trusted local operator function `issue_inspection_session(connection, actor, instance_id, principal_id=..., role=InspectionRole.DEVELOPER)`. Deliver the returned bearer once over a confidential channel. Use the operator-owned `PERSONA_INSPECTION_DSN` and `PERSONA_INSPECTION_INSTANCE_ID`; the CLI prompts without echo on an interactive terminal. For automated local use supply `PERSONA_INSPECTION_TOKEN` through a confidential environment. Do not place the real token/DSN in argv, shell history, screenshots, CI logs or source control. CLI only accepts an inspection credential, not an ordinary conversation application bearer. Actual scope is resolved by the F1 credential, not the environment's instance selection. Example commands (replace symbolic UUIDs with the authorized values):

```sh
persona doctor
persona inspect instance
persona inspect conversation
persona inspect turns --limit 20 --format json
persona trace --turn TURN_UUID
persona inspect context --turn TURN_UUID
persona trace --operation OPERATION_UUID --format json
persona inspect goals --tree
persona inspect strategies
persona inspect tasks
persona inspect task-dependencies --task TASK_UUID
persona inspect procedures
persona inspect runs
persona inspect run-steps --run RUN_UUID
persona inspect background
persona inspect memory
persona inspect thoughts
persona inspect emotions
persona inspect relationship
persona inspect events --correlation CORRELATION_UUID
persona inspect models
persona inspect budgets
```

Fixed state pages include `next_before` (ISO timestamp + | + UUID), pass it quoted to `--before` for the next page. This is a live keyset page, not a stable historical snapshot across concurrent updates. Goal tree covers the current page; parent outside page is explicitly marked, not a fabricated root. The following views are supported: conversation, turns, dialogue, dialogue-acts, summaries, memory, episodes, thoughts, intentions, predictions, goals, goal-relationships, strategies, strategy-selections, goal-evidence, tasks, task-outcomes, procedures, runs, operations, tools, notifications. Special views: instance, events, context, emotions, relationship, background, run-steps, task-dependencies, models, budgets. Nested details/events/background are bounded, not full keyset history. Models/budgets return explicit NOT AVAILABLE until F3/F4; doctor checks authenticated DB/schema, does not contact a model or claim live worker health.

For live collection, start the existing local authenticated application host with both trusted operator environment variables `PERSONA_DIAGNOSTIC_COLLECTION_USER_ID` and `PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID` matching the desired scope. Set `PERSONA_DIAGNOSTIC_LEVEL=DEBUG` (TRACE also allowed) to include measured conversation stages; INFO is default. Existing application DSN/model settings remain unchanged. Collection is opt-in and does not activate the persona. In a separate authorized terminal:

```sh
persona debug --follow --domain model --level debug
persona debug --limit 100 --format json
persona debug --follow --after 42 --format json
persona debug --since 2026-12-09T12:00:00+00:00 --trace TRACE_UUID
```

Follow polls no faster than configured interval (0.25–60 s, default 1 s); JSON follow is one page object per line. Persist the returned `next_after` with its instance to resume. `unavailable_collected` counts unavailable retained-history positions; `filtered` counts existing scanned records excluded by filter. Neither is a total loss metric for producer-side drops. Empty output means no matching collected records in that page, not proof no processing happened. Polling reauthenticates every page, so revocation/expiry terminates access. Ctrl-C exits without changing runtime state. No automatic reconnect across connection failure; resume from last printed cursor. Exit codes: 0 success, 2 invalid usage/config/cursor, 3 denied/target unavailable, 4 dependency/schema/runtime unavailable, 5 feature not implemented, 130 interrupted. Never prints raw DB/provider exceptions.

## Evidence and residual work

| Story | F2a candidate delivery | Required continuation |
|---|---|---|
| 147 | Turn/operation trace, recorded lineage and cognitive range correlation, actual dispatch/context/gateway/commit/retry telemetry | Exact retrieval inclusion/exclusion and context category usage, owner proposal decisions/late cognition and broader worker instrumentation, owner-safe prompt handling if enabled |
| 148 | Scoped paginated conversation/dialogue, summary, memory, reflection, intention, prediction metadata; emotion/relationship heads | Consent-gated source-current owner projections for actual values, corrections, mood/reaction/expressed/user-estimate distinction, relationship and retrieval evidence |
| 149 | Goal hierarchy/relationships, strategy/evidence, tasks/dependencies, procedure progress, operation/lease/effect/checkpoint, preparation certificate, tool/notification metadata | Owner-currentness/outcome qualification, ALIGN task reasons and detailed runtime readiness/worker traces |
| 150 | Installed local CLI, text/JSON, doctor, bounded filters/keyset pages, resumable collected tail and off-path host collection | Broader owner producer integration, isolated review/replay integration if useful; F3/F4 actual registry/budget queries; target-host performance and full launcher integration |

F2a is not formal F2 or Phase 3.5 closure. Metadata-first boundary is intentional: no raw prompt capture, arbitrary private SQL, actual content export, admin mutation, credential provisioning CLI or remote endpoint is exposed. Sensitive owner views must apply F1 consent **and** current source/retention policy before returning content; do not reuse historical stored values as current. Exact target-host overhead, global/local producer losses, full host shutdown and live multiprocess collection evidence remain unmeasured. One application-owned collection thread is tested as a local integration path; no separate production worker deployment claimed.

Regression candidates: [CLI contracts](../tests/test_p35_f2a_cli_contracts.py), [PostgreSQL developer CLI](../tests/test_p35_f2a_developer_cli.py), existing F1, Phase 0/1 and documentation tests. Test commands:

```sh
python -m pytest -q tests/test_p35_f2a_cli_contracts.py tests/test_p35_f2a_developer_cli.py tests/test_documentation_consistency.py
```

Run database tests only on disposable migrated PostgreSQL via TEST_DATABASE_URL. Local clone unavailable (GitHub DNS resolution failed); local Psycopg/PostgreSQL unavailable. New tests not executed locally, exact candidate CI pending. No new test pass, acceptance promotion or production deployment claim.
