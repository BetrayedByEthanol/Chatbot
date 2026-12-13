# F7c3d13 — Exact disposition bundle and atomic authorization consumption

## Baseline and authority

PR #291 merged at `b869fece9824a360731872b47e289185891921a4`; head `e1d2b8dff90a156ec6d2e070bc841ff9ddab0096` passed Phase 0 49071439368 and Phase 1 49071439354; Codex reported no findings. The v2.5.1 scoped ownership, retention and authorization boundaries remain. Migration 0149 adds exact bundle coverage and a reserved consumption shape; no destructive activation or live authorization consumption.

## Exact direct coverage

The bundle command binds one existing MemoryRemovalPlanRequest, a distinct request ID, exact current governance revision, and a canonical sorted list of distinct owner review IDs. Empty lists are accepted for discovery only. Every review must be from the same trusted local principal and scope and match the entire prepared target (including historical/review revision). Multiple principals assembling one bundle are not supported in this increment.

The database-owned `memory_disposition_bundle_events` and `memory_disposition_bundle_required` functions derive the required set from actual scoped authoritative links, not caller counts or generic payload search:

| Required kind | Exact identity |
|---|---|
| DIRECT_MEMORY_REMOVE | One prepared Memory parent/manifest |
| CANDIDATE_ARCHIVE | Every directly linked explicit/model candidate, including origin |
| RECEIPT_RETIRE | Every exact typed Memory write receipt for the target |
| EVENT_RETIRE | Every direct revision event and exact withdrawn source input event |
| EVENT_CLEAR_PAYLOAD | Separate approval for every such event |
| DELIVERY_RETIRE | Every nonprocessed existing direct-event delivery (claimed/invalid states block) |
| OUTBOX_RETIRE | Every undispatched existing direct-event outbox |

Successful processed deliveries and dispatched outbox entries are preserved, not reclassified. Their exact identities, timing/state and consumer bindings are pinned in the inventory as well. A missing direct event/outbox, unrecognized payload shape, invalid lineage or outstanding claim blocks the complete bundle. Unknown consumer history, late subscribers not represented by actual rows, external payload objects and other owner copies are not inferred complete. Scope is the seven existing direct disposition classes, not all copies in the system.

Preview uses one repeatable-read read-only transaction. It recomputes the original prepared manifest, direct FK graph and all eight original activation guards, current policy/holds/age/expiry, actual exact object set, original immutable owner review/event evidence and each reviewed object pin. It reports required, missing, unexpected and duplicate object tuples; equal counts with a substituted ID are insufficient. Any error/stale member fails closed; only an exact match yields a domain-separated digest of scope/principal, canonical request, effective policy/governance revisions, manifest, inventory and review pins. The inventory includes all current direct event/outbox/delivery metadata (including successful records); raw payload, key, fingerprint, source label or diagnostic text is not included. Consumer bindings are private metadata inside the digest, not displayed. Review expiry is checked against the database clock.

All inventories/review IDs are bounded to 256 rows each with lookahead; the bundle has a five-second cooperative assessment budget and statement/lock limits. Overflow is rejected, not truncated. This is a conservative direct comparison; future large scopes need a reviewed bounded manifest/pagination contract.

## Reserved all-or-nothing consumption

`memory_disposition_bundle_consumptions` is one immutable row containing the entire canonical review-ID array, exact scoped prepared target, governance/policy revisions, principal, all three pins, confirmation digest and event reference. The scoped Memory identity is unique. The insertion trigger takes the same governance scope lock, rechecks epoch, applicable holds, preparation/review/historical pins, expiry, exact member principal/target/manifest, request-ID collisions, no previous consumption and set equality against current required tuples. It rejects missing and duplicate coverage, including equal-count substitutions. The uniqueness constraint and scope lock prevent two consumption rows for a prepared target; subsequent governance/owner review appends cannot reuse the bundle ID or issue new reviews for the consumed target.

The private `_stage_bundle_consumption` primitive requires an existing READ COMMITTED write transaction; it has no standalone commit, external callback, or CLI action. It uses a savepoint so a failed staging attempt cannot leave a partial event/outbox or receipt even if the outer caller catches a Python exception. Lock order: governance scope, pending erasure request, exclusive historical watermark, sorted exact direct event rows, sorted exact child delivery/outbox rows, prepared parent and typed receipt rows. Existing prepared-owner/source fences prevent new linked rows and normal owner admission/amendment cannot add a receipt to the retracted prepared identity. Event row UPDATE locks conflict with existing delivery/outbox SHARE fences; exact child locks use NOWAIT to avoid waiting in reversed lock order. Contention aborts staging. This is a bounded reserved transaction participant, not a continuous global maintenance lock or a DB-role security boundary. Arbitrary SQL writers and bypassed trigger privileges are outside the normal owner trust contract.

After acquiring locks, it revalidates the entire bundle and exact principal confirmation, and stages one immutable consumption row plus a metadata-only staged event/outbox. Historical review reads project consumed membership; repeat application or new review for consumed target cannot produce a fresh grant. Staging is **not** a removal receipt; logical_owner_removal_committed, execution_authorized and transaction_commit_authorized remain false.

Two independent barriers remain deliberately in force:
- `memory_bundle_consumption_activation_disabled CHECK(false)` prohibits production insertion.
- `memory_bundle_effect_commit_disabled`, a deferred constraint trigger, prohibits commit even if the insertion CHECK were removed in a synthetic fixture.

A future reviewed owner transaction must replace these barriers together with verified exact effects, one-time consumption and an actual owner-effect receipt in the same commit, not simply enable the staging function. It must handle intended predecessor transitions (archive before deletion, event retirement before payload/consumer terminal dispositions), exact affected rows, postconditions, final fences and recovery. No consumption is independently committed in this increment. All eight prior removal/audit activation CHECKs remain unchanged.

## CLI and restoration

Use the existing trusted local admin scope/principal:

```sh
# review_ids=[] discovers exact required object tuples
persona-admin memory-disposition-bundle-preview < bundle.json
# After individually recording each required review, preview with their exact IDs.
persona-admin memory-disposition-bundle-history --request BUNDLE_UUID
```

No apply/consume command exists. Preview match is not execution permission. History is exact opaque historical evidence only (no production rows until later activation).

Preserve Memory v1/v2 and governance v1 checkpoint domains. Governance checkpoint v2 wraps the existing governance v1 digest and pins bounded consumption history, exact prior review digests/event lineage, membership uniqueness and the bundle constraint/trigger/inventory-function definitions:

```sh
persona-admin memory-governance-checkpoint-v2
persona-admin memory-governance-verify-v2 --expected-sha256 TRUSTED_GOVERNANCE_V2_DIGEST
```

Capture the latest governance v2 and Memory v2 pins independently outside the restored database. Older governance v1 alone cannot certify new bundle state. Quarantine remains mandatory for restore operations; offline history/checkpoint reads are allowed, preview is ordinary admin and denied during quarantine. Runtime startup requires the ninth insertion activation CHECK; full startup additionally checks the named bundle schema and deferred commit trigger. Missing or altered guards fail closed. No restoration match grants startup or execution authority.

## Validation

Two isolated pure contract tests passed locally: exact new contract and test Git blobs verified; the existing Contract base and imported type definitions reproduced from repository source. PostgreSQL/Psycopg absent locally. Added integration regressions for exact discovery, all required individual approvals, missing/duplicate/same-count substituted objects, wrong principal/scope, state and new-delivery drift, NOWAIT row contention, confirmation mismatch, production CHECK rejection, direct SQL incomplete/duplicate coverage, rollback-only staged consumption, second attempt rejection, immutable history, deferred commit denial, unchanged content, owner consumed projection, governance v2 drift, hold invalidation and CLI. Exact-head PostgreSQL CI required. Migration function delimiter pairs checked.

Remaining: actual owner-effect transaction and atomic postcondition receipt, independent deployment authority verification, cross-owner and external copy reconciliation, sensitive residual value remediation, and postactivation restore/startup release. This is not a physical-erasure or all-owner completion claim. No F7c4 or Phase 3.5 closure.
