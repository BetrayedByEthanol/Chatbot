# F7c3d5 — Content-free Memory schema and replay safety

## Scope

Implements the schema compatibility portion of the F7c3d4 tombstone contract, not deletion. Architecture v2.5.1 requires propagation of correction/deletion according to retention policy. CRA-13 governance is proposed; no deployment policy/hold periods, provider or backup contract approved by this migration.

Migration 0144 retains the existing scoped Memory UUID and revision composite keys and all existing FK targets. No new table containing duplicate content, no data rewrite, no deletion or slot release. An explicit `content_state` discriminates PRESENT and TOMBSTONE; independent named `*_tombstone_activation_disabled` CHECK constraints require PRESENT for every production row. Do not remove these constraints outside the future separately authorized owner migration.

| Surface | PRESENT (existing behavior) | Reserved TOMBSTONE shape |
|---|---|---|
| Parent | Existing slot/kind/value, confidence, epistemic/privacy classifications, source timestamp/quote/label required | All those fields NULL, expires_at NULL, record_status RETRACTED; scoped UUID/version/source conversation and turn FKs/timestamps retained |
| Revision | Existing content, confidence, source timestamp/quote/label required | Those fields NULL; retain opaque parent/version/event/source conversation and turn FKs, action/status history, recorded time and existing approval link |
| Slot uniqueness | Existing unique scoped kind/subject/predicate, even when retracted/prepared | All semantic keys NULL; default PostgreSQL NULL-distinct uniqueness permits new independent identity in same former slot; no slot hash |
| Child content | Existing immutable preparation/withdrawal fences | Not erased or redacted by this migration; each required owner action must be reconciled before activation |

Shape checks require full content for PRESENT, forbid partial nulling, forbid active tombstones and forbid content/sentinel values on a tombstone. Parent and revision shape guards are independent. Retained opaque provenance is private metadata, not anonymous or automatically approved audit retention. A future transition must atomically validate the prepared manifest, all child dispositions, all source withdrawal and review fences, and the final chain before dropping the activation barrier; no generic SQL bypass. Tombstone parent/revision are immutable and may not acquire or change linked copies. The existing preparation guard is preserved, not relaxed. No production path can write a tombstone today.

## Read and replay boundary

`MemoryIdentitySnapshot` is separate from `MemoryHit`; an identity has scope, UUID, version, record_status and content_state only. Normal recall and private content projection require PRESENT and existing ACTIVE/normal/eligible conditions. Original historical status metadata stays separate from content; a tombstone is never a Memory hit. Exact scoped trusted local operator can read identity and historical write receipt by opaque IDs without exposing source text, semantic keys or request fingerprint. Only allowlisted Memory admission/amendment receipt types with exact target ID, validated result shape and matching event/version are accepted. A historical receipt contains the original metadata outcome, explicitly replayed, plus current identity metadata. It grants no new command or execution authority.

Direct Memory command replay retains the existing exact request-fingerprint check and metadata-only result. A new correction/retraction against a content-free identity is denied. Existing candidate approval previously reconstructed an admission/amendment command from candidate/source text; for content-free targets fail closed before command reconstruction. Do not weaken fingerprint/expected-version/generation validation to pretend a historical read is exact approval replay. Use the independent historical receipt read. Existing live candidate behavior unchanged. No general event replay or candidate content deletion implemented. Old idempotency fingerprints may encode low-entropy private inputs; their approved redaction/retention is still required, and this read API never exposes them.

## CLI

```sh
persona-admin memory-identity --memory MEMORY_UUID
persona-admin memory-write-receipt --memory MEMORY_UUID --receipt RECEIPT_UUID
```

Native dependency inventory v4 exposes content state; no new native mutation. No application/inspection authority granted. Normal inspection remains governed by existing content projection. The new read is exact and repeatable read only, including inactive owned scope.

## Future activation gates

No content-free tombstones in production until a separate reviewed migration and owner-specific erasure command implement the exact authorized transition. Retain the identity and source fences through restoration; never reassign an old UUID. No semantic prohibition on fresh independent authenticated evidence after future slot release. Existing source withdrawal is necessary to prevent old-source re-admission, not proof of full copy closure. Restore from pre-erasure backup must replay verified tombstones and withdrawals before serving reads, model work or old event consumers. Child candidates/support/components, entity evidence, unlinked slots, original sources/outputs, audit/event payloads, untracked transitive copies, providers and backups require their own contracts. No deletion/propagation/phase acceptance is claimed.


## Validation approach

The production guard tests require both full existing content and denial of a syntactically valid tombstone. A separate PostgreSQL test probes the reserved shape on synthetic fixture data in a force-rollback transaction, removing **only** the two new activation checks transactionally; all existing FKs, identity guards and linked-copy fences remain active. It tests content-free reads, historical metadata replay, non-revision/immutability, fresh independent slot admission with a new UUID, and rollback of all schema and fixture changes. This is not a production erasure procedure. A separate genuine prepared-request test verifies old-source denial and that the actual occupied slot remains reserved. No operations or background worker jobs introduced by these tests. Exact-head PostgreSQL CI required.


### Local verification

The exact new metadata contract regression passed in an isolated local copy of the retrieved type definitions and test source (Pydantic 2.13.5; 1 passed). PostgreSQL and Psycopg are unavailable in this runtime. Migration execution, actual scoped receipt read/revision-event consistency, ordinary and unchanged admission receipt replay, inactive/scope controls, synthetic transactional schema probe, prepared-source denial and full regressions require repository CI. No production content removed and no activation barrier lifted outside the rollback-only fixture.


### CI follow-up: source predicate parity

Phase 0 run 49013687984 (job 150758694772) at `2a63827e9ed8cee6e08982932571d591d82b6219`: 4385 passed, 1 failed, 16 skipped. Phase 1 run 49013687995 passed. The failure in `test_sql_raw_source_policy_matches_existing_memory_predicate_and_scope` exposed drift between the new Python PRESENT eligibility condition and the expanded SQL functions from migration 0142. Update the unreleased migration 0144 to replace both SQL source functions, adding the same condition to both raw-context copies and the extraction copy of the linked eligibility predicate. Keep the existing full predicate parity assertion; extend it to extraction, with positive, cross-scope and superseded source checks. Extend the rollback-only synthetic tombstone probe to verify exclusion by both SQL source gates. No activation constraints or existing eligibility conditions relaxed. Corrected-head CI remains required.
