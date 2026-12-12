# F7c3d2 — Memory erasure planning and dependency inventory

## Contract and scope

Architecture v2.5.1 §§5, 12, 19.3 and PPA-US-118 require deletion propagation and prevention of stale derived reuse. The proposed CRA-13 and the existing 07B1/07B2 owner lineage work define the prerequisites, not approval of destructive work. PR #280 added an independent collected-diagnostic policy. It does not authorize Memory erasure.

A trusted local operator with the existing explicit PERSONA_ADMIN_* scope can inspect the exact immutable pending request (memory UUID, erasure request UUID, requested version). Inactive owned instances are allowed; no selection change. No application or inspection ingress, mutation, policy installation, new approval digest or execution. The original Memory request and reviews remain immutable/pending. Wrong scope/request/version denies. A current target is RETRACTED at the requested version; an inconsistent legacy target is a separate remediation blocker.

## Inventory semantics

Fixed owner queries run in a repeatable-read read-only transaction with 1s lock timeout, 2s per statement and a 5s between-query budget. No model or external calls, no row locks or content export. The exact owner slot is read internally only to find candidates/reports; slot keys, values, quotes, event bodies and source text are never emitted. Source IDs are scoped sensitive metadata. No retained plan artifact; do not copy private inventory to source control or routine logs.

| Surface | Known relation | Interpretation / future owner responsibility |
|---|---|---|
| Memory | Exact identity, revisions, supports, meaning components and associations | Decide necessary non-content tombstone/provenance and removal of every content copy. |
| Candidate/source anchors | Direct target or same slot reports and candidates, including unresolved meaning notices | Conservative candidate source set; a newer different claim may be independent, not content to erase. |
| Conversation | Direct turn response, raw turn arrays, explicit Memory recall reference, broad historical and legacy fences | Review shared turns and outputs; broad fence is not a fact-specific dependency. |
| Summary/episode/pattern/entity | Source arrays, legacy source ranges, summary/episode links, pattern membership, entity evidence | Known links, not complete transitive derivation closure. |
| Cognition and affect/relationship | Cognitive source arrays/range, episode links, reflection/job and intention links, direct source appraisals/preferences | Further learned projections, related reflections and late inference need their own contracts. |
| Dialogue, Goal, Task and Procedure | Direct source and response/approval references, private revisions and publisher-owned shared template versions | Do not erase independent approved tasks or shared templates from a same-source match; no cross-user expansion. |
| Runtime, diagnostics, model routing and governance | Known top-level event fields, revision/request events, outbox, deliveries, receipts, known metadata references and scoped pending operations | Nested payloads, indirect workflow state, results, consumer replay and audit retention unresolved. |
| External / physical | No verified live inventory | Process buffers, previous exports, caches, audio, provider stores, WAL, backups/replicas and restore rules require actual deployment evidence. |

At most 128 source anchors and 256 entries per expanded group (one extra to detect overflow). Group counts are capped lower bounds when truncated; downstream groups also inherit upstream omissions. Overlapping groups are not additive. Zero matches cannot certify absence even with no truncation. Source/summary/cognitive range matches are possible dependencies; broad or legacy scope-only matches and pending operations are deliberately not attributed to this Memory. No recursive/semantic or cross-owner transitive closure is claimed. Query timeout fails the whole preview, not a silently incomplete success. Inventory version 1 and observed time/historical recall revision are diagnostic metadata, not a stable commit token.

## Pending identity protection

Existing normal Memory amendment allowed CORRECT on a retracted record. A pending request pins that retracted revision; reactivation could invalidate the request and revive eligible context. The request owner already locks the Memory row before recording the request. New amendments check the pending request while holding the same row lock, before evidence or mutation; a historical exact receipt still replays. Migration 0141 rejects revision/identity/status/content/provenance changes for pending targets even with older writer code. No new deletion or blanket prohibition of correction of ordinary retracted records. Existing privacy/expiry controls remain. No automatic repair of pre-existing inconsistencies; the inventory reports the mismatch. Old-source extraction, creation of alternative identities, future deletion tombstones and transitive late-result fences are **not** fully solved by this identity guard.

## Operator workflow

Select a pending Memory request in native Retention, then Dependency inventory. Alternatively:

```sh
persona-admin memory-erasure-plan --memory MEMORY_UUID --request ERASURE_REQUEST_UUID --version REQUESTED_VERSION
```

The existing retention review remains a separate exact approval workflow; the inventory does not advance its revision or certify its external references. New source evidence can change the next preview. No "apply erasure" command exists. Any future destructive owner action must bind an approved deployment policy/processing basis, actual copy inventory, source and shared-evidence disposition, owner-specific erasure and late-write fences, audit/replay contract, backup/provider restore handling, and fresh exact authorization after revalidation. A plan snapshot alone cannot authorize it.

## Acceptance

Tests must verify scope and request pinning, known links and conservative matches, bounded counts, no raw content or private cross-scope data, no mutation or operation admission, native/CLI readback, pending identity guard and historical replay, and existing lineage regressions. Remaining F7c3d and US-160 are open. Actual deployment approval, complete owner deletion contracts and restore evidence are blockers; F7c4 is not claimed complete.


### Candidate verification

One driver-free exact-request contract test passed locally in an isolated copy using the existing Contract base. No full repository checkout, PostgreSQL, Psycopg or GitHub DNS is available in this runtime. The added integration fixtures exercise a genuine approved Memory request with retained revisions, canonical recall and synthetic legacy summary/episode/job rows through the actual schema, scoped isolation, nonmutation, bounded expansion, replay and pending revision protection, native/CLI readback and inactive scope. Native smoke additionally verifies that an unselected request cannot load operator authority or initiate a planning request. Exact-head PostgreSQL and GUI CI remains required; no production request was executed.
