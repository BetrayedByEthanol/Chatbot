# F7c3d — Approved retention policy boundary and owner-specific erasure

## Authority and scope

Architecture v2.5.1 §§5, 12, 19.3 and PPA-US-118 require privacy-aware retention, retrieval exclusion and deletion propagation across authoritative and derived copies. CRA-13 proposes detailed governance prerequisites. The repository's 07B1 inventory and 07B2 lineage gates are starting evidence, not proof of complete erasure. No deployment-specific period, processing basis, legal hold rule, provider contract or verified complete inventory has been approved in this checkpoint.

**Decision:** implement the smallest owner-specific enforceable contract using the already bounded collected diagnostic sink. It is not a general policy engine, shared deletion registry, new scheduler or extension of application permissions. Approval is explicit at actual deployment, not implicit on merge. All other policy rows remain undecided; do not activate destructive handling based on a proposed matrix.

## Deployment decision matrix

| Data/copy class | Owner | Current boundary | Required approval / missing contract |
|---|---|---|---|
| Collected diagnostic metadata | Diagnostics | Existing 900-second ceiling, 1024 per-scope cap | Explicit narrower/equal max age, purpose/visibility under existing inspection authorization, actual deployment policy + inventory + authorization references; exact cutoff command below |
| Producer buffers and inspection exports | Host / Inspection | Bounded local buffers; already disclosed copies not controlled by sink | Actual processes, recipients, media, buffer drain/deletion evidence |
| Raw turns, delivered/generated replies, summaries, dialogue and temporal projections | Conversation | Existing tracked lineage exclusion | Approved retention periods, source redaction/erasure and delivery/replay/late-write fences |
| Memory records, revisions, supports, candidates, entities, episodes and indexes | Memory | Retraction and pending erasure; tracked invalidation | Exact record/source/revision closure and safe deletion or redaction preserving necessary non-content lineage; no generic DELETE |
| Cognition, reflection, affect, relationship and learned projections | Respective owners | Existing correction/revocation fences | Sensitive inference consent/purpose, owner erasure and late-inference fences |
| Goal/Task/Procedure data, authorization and external research | Domain owners | Existing scoped immutable evidence and corrections | Dependency and provenance closure; preserve other users' shared definitions |
| Runtime/event/outbox/command/receipt/audit data | Runtime and each producer | Immutable journal and recovery contracts | Minimized audit metadata, lawful retention/hold rules, content redaction strategy and event replay/consumer checks |
| Embeddings, caches, exports, audio, evaluation artifacts | Actual copy owner | Deployment dependent | Inventory, exact deletion adapters and acknowledgment evidence |
| WAL, backups, replicas, provider copies | Deployment operator / processor | Outside live logical deletion | Backup retention, restore-time erasure replay before service, provider obligations and independent confirmation |

Deployment must specify purpose, source categories, sensitivity, authorized visibility, processing basis/consent/revocation, duration/expiry basis, holds, copy locations and owner, deletion method, restore behavior and evidence for each applicable class. Do not copy private policies or inventory content into logs or this repository. Opaque references are attestations only. This document is a technical contract, not legal advice or a compliance certificate.

## Exact diagnostic owner policy

Use trusted local configuration authority (user, instance, principal). Scope is one instance even if inactive. It cannot be supplied by an application or inspection bearer; no permission or selection change. The existing read authorization and diagnostic content restrictions remain intact.

`APPROVE_DIAGNOSTIC_RETENTION`: request UUID, expected revision, explicit max_age_seconds (1..900, within existing ceiling), policy_ref, inventory_ref, authorization_ref. Revision 0 is legacy behavior, not an approved policy. No period is installed by migration. A later policy may keep or shorten max age, never extend or clear the cutoff. The owner's short transaction locks the collector scope and shortens extant expiries using LEAST, without extending original producer expiry. Existing expiry filtering immediately excludes expired rows; existing pruning/collection removes them. Policy approval can therefore cause existing rows to expire earlier; review this consequence before confirmation. No new timer or purge worker.

`ERASE_COLLECTED_DIAGNOSTICS`: request UUID, expected positive revision, exact currently approved policy_ref and inventory_ref, separate authorization_ref, explicit UTC/offset-aware through timestamp. Cutoff must advance and cannot exceed live DB time. Deletes only that scope's collected diagnostic rows with recorded_at <= through. The scope lock serializes against collection; the persisted cutoff and database trigger reject late/replayed insertion through the same timestamp and cap expiry of newer rows. Existing sequence high-watermark is preserved (erased positions appear as unavailable gaps). No selection or operation mutation. Bounded at existing owner cap; over-cap unexpected data blocks. Concurrent expiry pruning may reduce actual affected count. Preview count is informational, not an exact set or a guarantee of count at commit; authorization covers the exact scope/time predicate. Event/outbox and immutable receipt are atomic with the head and owner state. Replay is historical, not repeated deletion.

## Operator workflow

```sh
persona-admin diagnostic-retention-show
persona-admin diagnostic-retention-preview < approved-diagnostic-policy.json
persona-admin diagnostic-retention-apply --confirm SHA256_FROM_PREVIEW < approved-diagnostic-policy.json
persona-admin diagnostic-retention-receipt --request REQUEST_UUID
```

Same preview/apply/receipt path for the exact erasure command after independent approval. No example deletion period or current cutoff is silently selected. CLI JSON schemas are the typed commands in diagnostic_retention_contracts.py. Keep JSON files confidential; only opaque UUID references and typed parameters are accepted. Use deployment-approved references, not generated placeholders in production. No direct SQL purge or unattended migration deletion.

## Failure and evidence boundaries

- Stale revisions, incorrect digest/principal, wrong scope, unsupported extensions, future/nonadvancing cutoff or missing policy/inventory deny the action.
- Old producer batches are fenced in the database even if the producer uses an earlier collector binary. In-flight inspection that read before commit may still disclose that already-read metadata; process buffers and previous exports are not erased by this action. No claim of erasing other copies or physically overwriting PostgreSQL pages/WAL.
- Audit receipt records counts and opaque identifiers; no diagnostic bodies copied. Retention of the receipt itself needs the audit policy.
- Rolling back must preserve the cutoff and insertion fence; removing them could resurrect retired records. A backup restored to an earlier head is not safe for production until reviewed erasure replay is implemented and verified.
- No automatic Memory-request resolution. Existing pending requests remain pending even if the diagnostic policy is approved. Do not reuse a diagnostic approval reference as proof of Memory erasure.
- The native Retention page has a separate collected-diagnostics section, with lazy trusted authority, blank age/cutoff/action inputs, exact frozen preview/confirmation and historical receipt. Navigating clears form snapshots without applying any command. The existing Memory review controls remain separate.
- Database head cannot skip or regress revisions, extend the age, or clear/retreat the cutoff; a deferred constraint trigger requires a matching immutable receipt for each new head. The existing collection sequence is independent.
- Broader Memory/source/derived deletion, backup/provider propagation and formal US-160/Phase 3.5 closure remain outstanding. Actual deployment approval must be obtained independently.


## Validation

Two pure contract tests passed in an isolated local run using the retrieved contract/test source and the existing Contract base definition (Pydantic 2.13.5). This was not a full repository run. PostgreSQL/Psycopg and GitHub DNS are unavailable locally. Added real PostgreSQL regressions cover explicit scoped approval and shortened expiry, old collector replay after erasure, late uncollected records, cutoff/revision denial, immutable receipts and database head protection, scope isolation, tail cursor gaps, native and CLI receipt recovery, pending Memory preservation and overlapping collector/owner transactions. Extended the mandatory native GUI smoke fixture to verify lazy authority and blank policy inputs. Exact-head Phase 0 and Phase 1 CI remain required. No real deployment policy or erasure was applied.
