# P3.5-F2b — Private state and deeper subsystem diagnostics

9 December 2026. **Status:** merged [#253](https://github.com/BetrayedByEthanol/Chatbot/pull/253) as `ab082ee2520c0d580442a091e237d953c0f1e435`. Exact tested head `d987e91495eff5185cc369eb664c1cd99d127fdb`: [Phase 0 passed](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48371710869), [Phase 1 passed](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48371710788). Remaining F2 diagnostics continue in [F2c](p35-f2c-processing-diagnostics.md). Base main `16a0139d48db169ac9f79bf2fc3ab55926861f8c` (merged #252). F2a tested head `743272577c155e97e6444e343827be4914ee9d41`: [Phase 0 passed](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48356180411), [Phase 1 passed](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48356179922). [F2a](p35-f2a-developer-cli.md) · [Plan](phase3-5-plan.md) · [Supplemental stories](phase3-5-user-stories.md).

## Scope and implementation

Reuses the existing F1 audited inspection identity, live consent, owner source policies and historical revision fences. No new runtime, scheduler, synthetic execution actor, administrative mutation, unrestricted SQL or raw model I/O capture. All private reads are explicit opt-in; metadata commands remain default. The operator owns the local DSN and terminal; this is not remote/untrusted-client isolation.

- [private_inspection.py](../src/persona_agent/private_inspection.py): 15 fixed private projections. Evaluate a bounded candidate page against the existing owner currentness policy. A withheld record retains permitted metadata and null content, not a stale value. Conversation views exclude ineligible source turns and undelivered, invalidated, nonreusable or knowledge-excerpt assistant content. No archive reconstruction or unrestricted document/secret access.
- [inspection.py](../src/persona_agent/inspection.py): keep existing consent/session locks and audit transaction; recheck sensitive expiry after query and before release. Recheck historical revision at the end of private and deeper diagnostic reads. Concurrent invalidation denies the result; no fallback to obsolete evidence.
- [subsystem_inspection.py](../src/persona_agent/subsystem_inspection.py): effective Task completion and unmet dependency pins, owner goal alignment and recorded assessments/closures, current Procedure step evidence and independent verification, persisted ALIGN-01 ledger with observed version comparisons, and recorded canonical retrieval outcome/feedback. Distinguishes recorded outcomes from current evidence and executable authority. Does not claim complete admission checking, recompute full Goal achievement, or fabricate retrieval ranking.
- [affect_context.py](../src/persona_agent/affect_context.py) and [conversation.py](../src/persona_agent/conversation.py): persist typed intended reaction guidance actually included in committed model response context. Migration 0117 adds a nullable response field; old responses remain unknown. No extra inference or classification of generated text. Private affect view distinguishes baseline, effective simulated mood, tentative user affect with confidence/expiry, recorded appraisal, intended reaction/delivery status and unrecorded expressed affect. Relationship view exposes current explicit preferences and owner-projected rapport.
- [worker_diagnostics.py](../src/persona_agent/worker_diagnostics.py): existing leased summary and cognitive operations emit actual claim, gateway completion/failure (duration, count, character count), owner commit/replay, and operation completion or failed attempt. Migration 0116 extends the typed diagnostic code constraint. Operation traces add summary/cognition job references. No new inference, retries, claims, or duplicated prompts/results.

## Local usage

Use the existing F1 application-session consent approval and operator issuance process described in [F1b](p35-f1b-consent-collection.md). Choose an exact content category and inspection recipient. A private-read credential is not an export grant, nor does it authorize a different category.

| Content class | Private views |
|---|---|
| CONVERSATION | turns, summaries, dialogue, dialogue-acts |
| MEMORY | memory, episodes |
| COGNITION | thoughts, intentions, prediction (exact ID) |
| AFFECT | emotions |
| RELATIONSHIP | relationship |
| WORKFLOW | goals, tasks, strategies, run-steps (exact run ID) |

```bash
persona inspect memory --private
persona inspect thoughts --private
persona inspect emotions --private
persona inspect relationship --private
persona inspect goals --tree --private
persona inspect prediction --prediction PREDICTION_UUID --private
persona inspect run-steps --run RUN_UUID --private
persona inspect memory --private --export --format json

persona inspect task-status --task TASK_UUID
persona inspect goal-status --goal GOAL_UUID
persona inspect procedure-status --run RUN_UUID
persona inspect alignment --epoch 1
persona inspect retrieval --turn TURN_UUID
persona trace --operation OPERATION_UUID
```

Private display defaults to a text terminal. JSON output and non-interactive stdout require explicit `--export` plus separate export consent. The policy governs CLI output, not OS-level recording, redirection after release or copies made by authorized readers. Text can contain user-provided sensitive values: owner eligibility is not generic secret detection. Never attach real private output to issue reports or CI artifacts without separate authorization. Export records are not a new database snapshot or a complete archive.

Private pages default to 20, maximum 50, with the existing timestamp/UUID cursor on paged views; affect replay is bounded at 128 historical contributions, otherwise current mood/rapport is unavailable instead of stale. Alignment metadata pages max 200, with `--after-task`; Procedure steps and related evidence lists are bounded. Missing data or a null value is not proof of no activity. These are conservative implementation bounds, adjustable after review rather than new architecture requirements.

For summary/cognition worker hosts, existing collection remains opt-in via `PERSONA_DIAGNOSTIC_COLLECTION_USER_ID`, `PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID`, and `PERSONA_DIAGNOSTIC_LEVEL=DEBUG`. One explicitly configured scope per host collector; existing bounded process-local buffer and retention apply. Off-path maintenance collects only that scope. No raw payloads or exception strings enter worker metadata. Other workers are not automatically instrumented by this change.

## Acceptance and residual work

| Story | Candidate evidence | Still open |
|---|---|---|
| 147 | Private views, real owner eligibility, bounds, audited read/export, concurrent withdrawal/expiry fencing | Broader owner inventory including restricted/document-specific projections under separately approved policies |
| 148 | Mood, reaction guidance, tentative affect, relationship and cognitive state, source withdrawal | Actually expressed affect measurement not implemented; no inferred replacement |
| 149 | Task/Procedure qualification, recorded Goal/ALIGN findings, partial version checks and recall observations | Full current Goal outcome assessment and exhaustive context/retrieval selection/exclusion reasons |
| 150 | Actual summary/cognition operation stages and correlated inference metrics | Other worker producers, measured deployment overhead, complete review-harness integration |

New tests: [private integration](../tests/test_p35_f2b_private_diagnostics.py), [CLI contracts](../tests/test_p35_f2b_cli_contracts.py), documentation consistency. Existing Phase 0/1 and domain regressions must remain green. Local executable validation is blocked in this environment (GitHub clone DNS failure, PostgreSQL and psycopg unavailable). CI results must be checked on the actual PR head; no passing F2b executable evidence claimed here.

No formal F2 closure or Phase 3.5 exit; F3/F4 model registry and accounting, F5 authorized commands, F6 remote boundary/admin UI, F7 integrated acceptance remain separate.
