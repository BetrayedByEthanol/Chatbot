# F7c3d4 — Memory owner preparation and tombstone contracts

## Decision and authority

The v2.5.1 privacy/retention requirements, CRA-13 proposal, and F7c3d1–3 contracts are prerequisites, not actual deployment approval. Current `memory_records` requires nonempty value/slot/source quote fields and occupies the unique user/instance/kind/subject/predicate slot. Revisions, support, components, candidates, entity evidence, and the immutable erasure request depend on that identity. Deleting the parent or replacing content with a dummy value would violate these contracts or risk false recall. This increment implements a durable **preparation and identity reservation**, not a content-free or completed erasure tombstone.

A trusted local operator can prepare only the exact pending retracted identity/version. The latest retention review must be the existing OWNER_ERASURE_CONTRACT_MISSING state with matching policy/inventory references, exact review revision and separately attested preparation authorization. These references are not independently verified policy contents. All direct revision/support and linked candidate/entity source turns must already have an explicit source withdrawal. Retraction evidence is also included. If an unrelated active Memory shares a source, F7c3d3 blocks its withdrawal; if an additional source is not eligible for that existing owner command, preparation remains blocked, not automatically broadened. No source is withdrawn by this command.

## Owner manifest and freeze

| Relation | Preparation | Future disposition (not enabled) |
|---|---|---|
| memory_records | Reserve original UUID and occupied slot; pending revision guard remains | Keep identity stub, remove slot keys, values, quote, confidence and unnecessary source metadata under approved schema; no sentinel values |
| memory_revisions | Freeze exact linked revision chain | Retain only approved non-content revision identity/event lineage; remove content and quote |
| memory_claim_support | Freeze direct support | Remove quote and any unnecessary provenance, preserve only approved necessary linkage |
| memory_meaning_components / associations | Freeze direct linked rows | Remove content and derived concepts; preserve no unapproved semantic key |
| memory_extraction_candidates / memory_model_candidates | Freeze rows with exact target/approved identity, including relink attempts | Remove or redact content under candidate owner; preserve approved non-content decision provenance only |
| memory_entity_evidence_links | Freeze direct linked rows | Detach/remove evidence with entity owner; do not delete independent entity or relations |
| explicit reports, same-slot unlinked candidates, notices, episodes, patterns | Not frozen by identity reservation | Review exact evidence disposition and each copy, not a blanket same-slot purge |
| source turns, responses, other owners, events, receipts, backups | Existing independent gates only | Separate owner contracts, redaction, replay and restore evidence required |

Manifest v1 is bounded to 256 rows per exact linked surface and 128 distinct direct source turns. It includes identifiers, versions, status, event/source IDs and component positions, not content, raw quotes, slot keys, concept keys or content fingerprints. Association rows with the same version/position are counted separately but their private keys are deliberately not fingerprinted. The digest covers this metadata snapshot, not an exact content hash or complete dependency closure. Any truncation, incomplete chain, stale version/review/revision or missing direct withdrawal blocks. A preview is repeatable-read/read-only; its approval digest binds principal, scope, command and manifest. Apply locks the request (retention review), Memory row (pending target) and historical revision (source/late owner writers), rechecks the manifest, then inserts immutable receipt and event/outbox in one short transaction. No locks across external work.

Deferred exact-linked copy guards acquire the existing historical revision SHARE lock and check OLD and NEW identities. New rows, changes, deletions and relinks involving a prepared identity are denied, including delayed transactions and old binaries. No global mutation lock or scheduler. Unlinked same-slot candidates can still exist; no blanket semantic/slot prohibition is added. Existing Memory metadata-only privacy/expiry updates remain possible. Preparation does not directly change source or record eligibility, but atomically advances the historical revision once, conservatively invalidating broad old context and ensuring writers at REPEATABLE READ cannot use a snapshot predating the marker. The receipt pins both reviewed and committed fence revisions. Existing retraction, source withdrawal and receipt replay remain independent. Later review/revision changes do not undo the freeze; a receipt is historical only. No cancellation or unfreeze API: any future release or destructive transition requires a separately reviewed migration and authorization.

## Future content-free tombstone contract

Proposed, not implemented as an erasure action:

- Preserve scoped opaque Memory UUID and final revision as non-content identity only, with exact erasure authorization/receipt and approved audit provenance. Keep the parent identity for existing foreign keys rather than cascade-delete shared evidence. Alter content-bearing schema and typed read models first; no normal Memory hit, owner content export, or reconstructed value may be produced from a tombstoned identity.
- Preserve separately authorized source withdrawal identities and restore them before reopening processing. Do not store a reversible or low-entropy hash of a deleted value or semantic slot. Source and receipt identifiers are still private metadata subject to audit policy, not anonymous.
- While pending/prepared, the existing UUID and slot remain occupied. After approved content removal, release the semantic slot only under a reviewed schema/admission contract; never reuse an erased UUID. Fresh independent authenticated evidence may support a new identity under that future contract, never historical replay or old source reconstruction. No permanent semantic prohibition by default.
- All replayed command receipts must be historical non-content outcomes, not re-admission or content delivery. Current MemoryWriteResult is identity/version/event metadata; other candidate/application/event payloads require explicit owner review. No event replay or backup restoration is certified by preparation. Future restore must reconcile tombstones/withdrawals against approved durable evidence before processing or exposing content, including recovery from snapshots preceding preparation or erasure.
- A future destructive command must have its own domain/approval digest, freshly verified deployment policy and holds, complete relevant owner/copy manifest, shared-evidence disposition and independent authorization. A preparation receipt/digest cannot authorize it. Keep erasure status pending until actual owner outcomes and propagation are evidenced; never equate logical removal with physical disk/backup/provider erasure.

## Operator workflow

Use the native Retention dependency inventory (v3 exposes historical preparation state). Then provide a typed JSON command with action PREPARE_MEMORY_ERASURE, identity_disposition RESERVE_EXISTING_IDENTITY, exact pending request/version, current review/historical revision and actual opaque policy/inventory/authorization refs.

```sh
persona-admin memory-erasure-prepare-preview < reviewed-preparation.json
persona-admin memory-erasure-prepare-apply --confirm SHA256_FROM_PREVIEW < reviewed-preparation.json
persona-admin memory-erasure-prepare-receipt --request REQUEST_UUID
```

No default action, retention period, automatic source withdrawal, user/inspection admission, content deletion, or physical tombstone activation. This does not resolve US-160 or F7c4. Actual destructive owner implementation and deployment approval remain blocked.


## Validation

One exact-command contract test passed locally in an isolated copy using the existing Contract base (Pydantic 2.13.5). Real PostgreSQL regression fixtures cover explicit review and source prerequisites, exact scope/approval, no content mutation, immutable receipt and metadata replay, stale manifest and revision denial, bounded manifests, preservation of independent same-slot candidates, OLD/NEW relink guards, delayed support commits at READ COMMITTED and REPEATABLE READ, CLI receipt, and inventory v3. A deferred constraint also checks that the new preparation marker commits with its exact historical fence. No worker operations are created by the new tests. Local PostgreSQL/Psycopg unavailable, so no local repository integration execution or migration verification; exact-head Phase 0 and Phase 1 CI required. No deployment data prepared or erased.
