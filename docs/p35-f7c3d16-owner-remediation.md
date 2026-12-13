# F7c3d16 — Owner-mediated remediation and late-write fencing

## Baseline and increment boundary

PR #294 merged at `5dafe9bb28a69da13ed2d32e50292985ccc2cd03`; exact head `d897969a556313c2227a0a5e2c619b0d16b758ca` passed Phase 0 49133475604 and Phase 1 49133475610, with no Codex code review findings. v2.5.1 domain ownership and the F7c3d15 distinction between reviewed dependencies and verified effects remain authoritative. This is a working candidate vertical slice: persistent Emotion/Relationship reconstruction, narrowly authorized P0 safety cancellation, fresh Summary/Cognition admission, and deferred source fences. It is not complete cross-owner erasure.

## Owner-mediated remediation

The exact `OwnerRemediationRequest` specifies a distinct request, existing review ID, fixed owner (EMOTION, RELATIONSHIP, RUNTIME), exact object ID and expected version. Preview verifies the same trusted local principal, matching owner disposition, current prepared target/manifest, governance policy/hold/age/expiry, and full known inventory pin from F7c3d15. The command accepts no new values, arbitrary mutation, free-form action, or executor permissions. A fresh principal-bound confirmation digest pins the planned owner transition and historical evidence revision/next expiry.

Confirmed apply serializes at the existing governance scope, locks the exact owner row NOWAIT before the historical fence, reassesses the review and owner action, and invokes the existing owner module. No locks span model/tool work. Owner DML, its existing P0 event where applicable, remediation audit event/outbox and one immutable `memory_owner_remediation_receipts` row share the same transaction. Failure unwinds all. A SQL append fence verifies exact review decision, principal, epoch, historical revision, expiry, unconsumed direct bundle, event/outbox and actual final owner state. This is a consistency fence inside the trusted local owner boundary, not independent authentication of operator-supplied approval references.

| Owner | Actual supported effect | Preserved / prohibited |
|---|---|---|
| Emotion | Rebuild stored valence/arousal/engagement from existing eligible, historically applied appraisal replay; advance version and evidence watermark. | Preserve baseline, last-source admission watermark, appraisal history and user-affect uncertainty. No arbitrary mood change. |
| Relationship | Rebuild stored rapport from existing eligible feedback in original order; advance version and evidence watermark. | Preserve factual interaction count, familiarity, timestamps and all preference/observation history. No fallback to superseded preferences. |
| Runtime/P0 | Cancel one exact known Summary, Cognition, text-tool or Procedure AGENT operation with independently proven direct withdrawn target source/range and reviewed cancellation decision. | Only NONE/READ_ONLY effect class and PREPARED effect state; no external dispatch, completed output, unknown effect, generic operation type, Task cancellation, automatic resume, or independent execution grant. |

A bounded replay (256 contributing rows per affect owner) fails closed if unavailable. Existing effective reads remain unchanged and continue to reject stale evidence; no blanket reset or model inference is introduced. Runtime queued/retry-wait/suspended work transitions through existing P0 cancellation; running or suspend-requested work becomes CANCEL_REQUESTED. Only actual CANCELLED is reported as stopped; exact worker acknowledgment/recovery remains P0-owned. A subsequent explicit producer retry (existing `retry_failed=True` authorization) may allocate a fresh Summary/Cognition admission only after a validated withdrawal-remediation cancellation receipt and current CANCELLED, undispatched NONE-effect operation with no committed owner output. Existing normal user cancellation remains terminal. No automatic retry or restart of old inference. Background epoch recovery remains separately governed by its existing coordinator.

One effect per review snapshot, because any version or inventory change conservatively invalidates global owner review coverage. Fresh inventory and review needed before another effect. Historical idempotent retry returns receipt, not a second action. Inventory remains a bounded observation, not an atomic lock over every other owner; the actual affected row and historical boundary are locked and revalidated. Receipt metadata contains no reconstructed mood/rapport, quotes, payloads, content hashes or arbitrary diagnostic values. At most 256 receipts per scope; fail closed at bound.

## Deferred owner evidence fences

Migration 0152 adds fixed deferred constraint triggers on 35 relations, using existing scoped historical recall lock and immutable whole-turn withdrawals. Fresh READ COMMITTED checks after the shared historical lock reject newly committed evidence referencing a withdrawn source; an older stronger-isolation snapshot cannot pass a changed historical row. Explicit SQLSTATE P7501 identifies this rejection. An ordinary writer that started before the withdrawal cannot persist late evidence after it. The withdrawal itself and existing source/Memory activation contracts are unchanged.

- Conversation: direct new responses, reusable raw lineage, assistant followups, dialogue referents, text tool results, summaries (exact recorded model-visible source arrays; conservative range fallback for legacy) and derived episodes.
- Cognition: committed job input arrays/episodes or legacy range, reflections (citation, job and direct related reflection), intentions (reflection/comparison), expectation revisions, predictions, comparisons and resolution lineage. Fresh repeated reflection links require eligible prior evidence.
- Emotion/Relationship: new appraisals, feedback-bearing/quote-bearing observations and preference revisions. Neutral, content-free factual interaction observations remain valid, as do existing protective corrections and historical records.
- Goals/Tasks: new sourced Goal, evidence, strategies/selections, task plan/outcome/confirmation/priority and outcome assessment. Both approval and source checked where present. Existing owner-controlled status/correction paths are not rewritten.
- Procedures: personal revisions, publisher-scoped shared version creation, runs, step events, AGENT grants/results, evaluation/adaptation proposals and decisions. No deletion of shared definitions.
- Runtime tool stages: direct source checks protect result staging. Procedure worker handles the specific late source rejection without keeping the result; text-tool failure path uses existing cancellation-safe settlement.

This is a fixed known-source write boundary, not a general transitive taint engine. Scope, row versions and existing owner eligibility/claim gates remain authoritative; new DB triggers do not replace them. They do not prove that a newly authored value contains no semantic copy, cover all updates, nested legacy links, external or unrepresented runtime outputs, or rewrite existing history. New summary exact arrays can omit withdrawn roots even when first/last range still spans those roots. Legacy ranges may scan their scoped source turns; additional deferred locks/queries and contention have not been benchmarked. Fail closed on contention rather than holding locks during inference.

## Administrative and restoration contracts

Trusted local admin only:
```sh
persona-admin memory-owner-remediation-preview < remediation.json
persona-admin memory-owner-remediation-apply --confirm APPROVAL_DIGEST < remediation.json
persona-admin memory-owner-remediation-receipt --request REMEDIATION_UUID
persona-admin memory-governance-checkpoint-v5
persona-admin memory-governance-verify-v5 --expected-sha256 TRUSTED_GOVERNANCE_V5_DIGEST
```

Governance v5 wraps unchanged v4 and pins typed remediation history, exact review/event/outbox evidence, new schema and late-write function/trigger definitions. Full startup checks expected schema and enabled deferred triggers; historical receipts/checkpoint are accessible under external quarantine. Matching historical evidence does not establish that a later projection is still current, that an operation remains stopped or that startup is authorized. Refresh independently retained v5 checkpoints after migration. No automatic quarantine release.

All ten previous destructive activation CHECKs and unconditional deferred bundle commit denial remain unchanged. Successful narrow remediation sets only `remediation_committed`; overall `owner_effects_verified`, `dependency_closure_complete`, `external_copies_verified`, `activation_ready`, `execution_authorized`, `erasure_confirmed` and `propagation_complete` remain false. No source body, candidate, revision, or cross-owner content is physically erased. Existing Goal/Task/Procedure approved objectives remain intact.

## Validation and residual work

One isolated pure contract test passed locally; new contract and test blobs matched Git hashes, existing Contract base reproduced exactly. No local PostgreSQL/Psycopg/pglast or complete checkout. Added actual PostgreSQL tests for a transaction started before source withdrawal, legacy range rejection, new exact summary excluding the withdrawn source, direct Goal source rejection, both stored owner rebuilds with preserved history, fresh principal/digest, late receipt failure rolling back owner DML, queued/running cancellation distinction, worker acknowledgment, explicit fresh summary admission omitting withdrawn evidence, immutable receipt and governance v5/schema checks. Exact-head PostgreSQL and live acceptance CI required.

Remaining: full owner-mediated invalidation/remediation of already persisted Conversation/Cognition/Goal/Task/Procedure evidence including transitive paths and shared publisher/consumer authority, general result/diagnostic/notification lineage, durable reconstruction acceptance across Background epochs, independent external/deployment/retention authority, residual metadata and external copies, final production authorization and commit enforcement, restore/startup release and recovery acceptance. No F7c4 or Phase 3.5 closure.
