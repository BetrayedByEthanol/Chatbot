# F7c3d8 — Content-free audit persistence and retired replay-key contracts

## Scope and authority

Build on F7c3d7, confirmed Architecture v2.5.1 and the CRA-13 privacy/retention proposals. This is a pre-activation schema and read/replay contract increment. It does not choose retention periods, approve audit retention, authorize physical removal, retire a live key, populate a production archive, or weaken any 0141–0144 fence. No additional runtime authority, generic journal redactor, scheduler, or cross-owner write is introduced.

## Reserved persistence

Migration 0145 adds the independent `memory_candidate_audit` mapping. Fixed columns contain origin, candidate UUID, scoped Memory UUID and version, status, source turn/event, target revision event and record time. A candidate UUID (including a deterministic UUID) is private metadata, not necessarily anonymous. No candidate body, slot, quote, confidence, model label or fingerprint is stored. The table references the exact prepared identity and scoped event identities, not the content-bearing candidate or semantic slot. Its insert trigger requires an exact frozen candidate and target revision plus withdrawn source; existing records are immutable. A named CHECK(false) blocks all inserts until separate policy and destructive-transition review. No automatic backfill, generic archive command or active capture.

`command_receipts.memory_replay_state` reserves LIVE and RETIRED. LIVE requires the existing non-null fingerprint; RETIRED requires NULL fingerprint, an allowlisted Memory write command, and an exact non-content MemoryWriteResult shape with no arbitrary JSON fields or result label. A transition requires an existing receipt and exact prepared Memory/revision lineage; key, scope, command type, receipt ID and outcome must remain unchanged. RETIRED rows cannot be changed or deleted. A named activation CHECK enforces LIVE for every existing and future production receipt. Other command families retain their existing contract.

The scoped uniqueness tuple is intentionally unchanged. The retained exact idempotency key is a reservation, **not** a privacy-preserving replacement for a sensitive key. A separate policy must decide whether retaining each original key is permitted. Sensitive key erasure may require a reviewed keyed reservation and independent key management/restore contract; do not retain unapproved semantic hashes, blanket-null keys or treat a removed key as available. No key-management subsystem is introduced here.

## Replay and read separation

- Normal exact Memory replay remains unchanged; mismatched payload still conflicts.
- The Memory receipt lookup explicitly rejects RETIRED before parsing any stored result. It locks the exact conflicting receipt for SHARE inside the short owner transaction; future retirement must serialize against replay. The unique key remains occupied and there is no fallthrough to a new command. Older binaries using a non-null command fingerprint also cannot match NULL.
- The existing historical write receipt read validates identity, version and event; it now reports LIVE/RETIRED, independently of command replay. The historical result's replayed flag denotes a historical projection, not permission to re-execute.
- `memory-candidate-history --memory UUID --candidate UUID --origin EXPLICIT_EXTRACTION|REVIEWED_MODEL` reads an exact prepared target and candidate under trusted local scoped authority. Reports LIVE_PROJECTION or ARCHIVED. No raw candidate content is selected. A content-free target cannot fall back to a live candidate. The original origin/status/revision mapping is evidence of observed lineage, not proof of the original decision actor or approval receipt.
- Both candidate approval queries explicitly exclude archived candidate IDs before loading candidate text. Prior source withdrawal checks remain. No archived projection authorizes approval. Other candidate ingestion, stale snapshots, candidate identity re-creation after future physical deletion, specialized consumers and generic admin receipt replay require review in the actual activation transaction. In particular, a future durable reservation/fence must handle concurrent reuse of candidate IDs after deletion; this pre-activation increment does not claim that guarantee.
- Direct removal and pre-activation restore v1 now verify both new activation CHECKs in addition to the prior tombstone guards. The existing six-surface checkpoint format is unchanged. Any missing guard blocks even if all other pins match. A post-activation restore version must independently cover archived mappings, retired reservations, and any key material before startup. Matching v1 is not startup authority.

## Validation

Added pure typed contract checks for exact candidate identity, storage state and historical-only receipt flags. Added PostgreSQL regression for real pending and prepared Memory, live historical projection and CLI, scope/origin/identity denial, non-disclosure, production-disabled archive/retirement and partial fingerprint clearing, unchanged FK contract, rollback-only synthetic archive insertion and immutability, retired exact and modified command denial, historical receipt still available, immutable reservation, missing restore guard, and full rollback preserving ordinary replay. The synthetic fixture removes only the two new activation CHECKs inside a force-rollback transaction; it never deletes source/candidate content or activates a production policy. Exact-head PostgreSQL CI required.

## Remaining activation blockers

Approved deployment policy and holds, actual archived-candidate retention approval and transaction, key sensitivity and reservation policy, candidate ID reuse fences under concurrency, receipt/event payload and consumer disposition, cross-owner source/derived copies, post-activation restore version and startup interlock, backups/providers/exports and fresh destructive authorization. No F7c4 or Phase 3.5 closure.
