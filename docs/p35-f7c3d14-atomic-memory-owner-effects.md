# F7c3d14 — Atomic Memory owner removal transaction and postcondition verification

## Baseline and authority

PR #292 merged at `8c026d8b84f553b45873260590373e999ddee532`; head `33047ddadf324427d88a8d488f52f095478f55f9` passed Phase 0 49119474432 and Phase 1 49119474474; Codex reported no code review findings. The confirmed v2.5.1 scoped ownership and proposed CRA-13 retention boundaries remain. This is the **reserved direct owner-effect implementation**, not production activation or a complete data-erasure workflow.

## Atomic owner effects

The private `_stage_atomic_memory_removal` transaction participant invokes the existing exact bundle staging primitive and then `_apply_staged_owner_effects`. It owns a savepoint within the caller's READ COMMITTED write transaction, never commits independently, never changes schema, and performs no external calls. Failure at any step rolls back both consumption and effects, including audit events and outbox. The stage takes the existing scoped governance/request/exclusive historical/event/delivery/outbox/parent/receipt locks; effects revalidate the exact same staged principal/target/digest and current pins, then lock bounded child rows with NOWAIT. Lock contention fails rather than waiting across reversed lock order.

Migration 0150 adds a server-stamped top-level staging transaction identity. Narrow pending-parent and prepared-copy fence exceptions apply only to the same scoped staged target in that transaction: six exact linked deletions (candidate requires matching archive/review), or exact revision/parent content clearing without changing opaque identity, historical metadata, scope or version. Ordinary writes, new copies, relinks, arbitrary changes and tombstone mutation remain denied by existing fences. This is not a new database privilege or authorization system; trusted operator and application owner boundaries remain. The stamp is technical private metadata, not a reusable permit.

The fixed effects sequence is:

1. Insert exact content-free explicit/model candidate archive rows from frozen authoritative candidate and revision lineage; preserve identity reservations.
2. Retire typed Memory write receipts and clear fingerprints without altering result metadata or releasing idempotency keys.
3. Retire every direct journal event, then clear the exact recognized payload and reference with its separate review ID.
4. Terminally retire every reviewed unprocessed delivery and undispatched outbox row with separate review IDs; do not fabricate success.
5. Remove the six linked content surfaces in the existing leaf-first sequence (associations, components, support, explicit candidates, model candidates, entity-evidence links). Compare returned row identity projections and transaction-local row locators to the locked set, not just row counts. Physical locators are never persisted or exported.
6. Clear revision and parent content fields to TOMBSTONE, preserving exact UUID, version, original source/event/approval links, historical action/status/timestamps. Do not remove independent entities, episodes or other Memory records.
7. Flush only the relevant direct deferred owner/source/preparation and historical watermark triggers; compare actual affected counts to the immutable preparation and verify all postconditions. Record the actual final advancing historical revision (existing row-level triggers may advance it more than once, so the reserved v1 +1-only receipt contract is not repurposed).
8. Stage one immutable typed effect receipt, metadata-only event and outbox, then force its structural postcondition constraint to execute before returning.

Postconditions include absence of all six linked content surfaces, exact tombstone chain, candidate archive/reservation membership, typed receipt lineage/retirement, exact event/payload dispositions, terminal review references, no outstanding claims/unprocessed undisposed direct rows, preservation of successful delivery and dispatched outbox evidence, unchanged source and identity lineage, historical fence advancement, current governance epoch and review expiry. Python compares bounded fixed before/after metadata, exact affected rows and required counts. SQL separately checks structural owner effects and receipt/event/outbox identity. A domain-separated postcondition digest pins bounded current metadata for offline re-verification. It does not hash raw content, source labels, keys, fingerprints or diagnostics. Consumer identifiers remain private inside metadata digest. No generic payload search, broad cascade or external deletion is introduced.

## Production activation remains disabled

All nine existing activation CHECKs remain unchanged. The new `memory_owner_effect_receipt_activation_disabled CHECK(false)` adds a tenth independent insertion barrier. The original unconditional deferred `memory_bundle_effect_commit_disabled` remains unchanged even if a structurally valid staged receipt exists. No public apply/consume/removal command, production DDL toggle or committed completion receipt exists. The new receipt type explicitly keeps logical_owner_removal_committed, transaction_commit_authorized, erasure_confirmed, propagation_complete and physical_erasure_confirmed false.

The synthetic test path stages the exact bundle with the original eight guards intact, then relaxes only the named row CHECKs inside rollback-only test transactions/savepoints. The production implementation contains no such DDL or switch. Both the actual full participant and late-failure savepoint are exercised in the fixture; the unconditional deferred commit denial is retained. A future activation migration must replace the preactivation assessment/guards and unconditional commit barrier with authorized execution and independently verified final commit conditions, not simply drop CHECKs or enable a CLI. Actual successful committed removal is deliberately not tested or supported by this increment.

The pending erasure request, original retention review, preparation, source withdrawal, candidate reservations, journal identities, governance history and related provenance remain. Source-turn bodies, explicit reports, external payload objects, provider/backups, unrelated/other-owner copies and retained sensitive metadata remain outside this direct owner transaction. The direct bundle's owner references are operator attestations, including evidence-link removal; separate independently verified entity/cross-owner disposition authority remains necessary before activation. Slot release after a tombstone is only exercised within synthetic rollback; no production identity/slot reuse. No physical or legal-compliance certification.

## Restoration

Preserve Memory v1/v2 and governance v1/v2 checkpoint domains. Governance v3 wraps governance v2 and pins exact staged effect receipts, verified postcondition digests and new schema/trigger/helper definitions. It rejects bundle history without a corresponding effect receipt, malformed or changed effect evidence, missing schema, and any production rows contradicting activation barriers. Prior Memory v2 schema evidence hashes change with the narrow trigger function amendments, so independently protected checkpoints must be refreshed under the reviewed migration procedure, never reused to certify a restored database without reconciliation.

Existing trusted local admin commands (read-only, including quarantine):
```sh
persona-admin memory-owner-effect-history --request BUNDLE_UUID
persona-admin memory-governance-checkpoint-v3
persona-admin memory-governance-verify-v3 --expected-sha256 TRUSTED_GOVERNANCE_V3_DIGEST
```
Mismatch exit 3; no match authorizes startup. Runtime startup additionally requires the tenth activation guard and full named effect schema check. Restore quarantine remains externally managed. Checkpoints retain existing 256-row surface bounds and cooperative time limits. No backup freshness, distributed hot restore or cross-owner/external effects are inferred.

## Validation and residual work

Two isolated pure receipt-contract tests passed locally: exact new contract/test and existing bundle-contract Git blob hashes verified; imported removal count/target, digest and Contract definitions reproduced. PostgreSQL/Psycopg absent locally. Added integration regression for all six nonempty linked surfaces, both candidate origins, exact journal and successful consumer/outbox preservation, original production guard rejection, no unstaged effect, late receipt insertion failure rolling back the whole bundle/effects/event and synthetic DDL, exact staged receipt/postcondition check, receipt evidence drift, retired replay denial, unrelated entity/Memory/source preservation, duplicate/immutable receipt, governance v3 checkpoint and deferred commit denial. All synthetic activation probes force rollback. Exact-head PostgreSQL CI required. Migration function delimiter pairs checked.

Remaining before production: independent deployment policy/hold/owner authority; cross-owner and external copy inventory/dispositions and residual sensitive value remediation; fresh execution authorization and reviewed production activation with final commit-time effect enforcement; restore/startup release and recovery acceptance; F7c4 reconciliation. No F7c4 or Phase 3.5 closure.
