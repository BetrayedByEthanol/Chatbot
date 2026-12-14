# F7c3d17 — Persisted Cognitive remediation and known-edge transitive closure

## Scope and baseline

PR #295 merged at `70f77e0a2d8436ab1a6346dc6995151e74cdf545`. This is the first bounded F7c3d17 vertical slice, extending the existing exact-review / owner-remediation protocol rather than inventing a second coordinator. It implements persisted Cognitive evidence rejection and selected transitive dependency coverage. It does **not** close all cross-owner dependencies or activate erasure. Architecture v2.5.1 domain ownership, CRA-05/CRA-13 and backlog PPA-US-118 remain the design trace.

## Known-edge closure

The F7c3d15 metadata-only inventory now follows three recursive, scoped paths to a fixed point: related reflection -> dependent reflection; parent goal -> descendant goal; prerequisite task -> dependent task (including cross-goal dependencies within the same persona scope). Existing linked intentions, variants/runs, operation roots, journal/outbox/delivery and diagnostics are included by the existing fixed projections where represented. A review is an obligation to assess possible dependence, not proof of semantic content or execution authority.

SQL UNION deduplicates identity recursion and terminates on finite graphs even with historical cycles. Existing statement timeout, five-second cooperative deadline, 128 source and 256 total identity limits remain. A larger inventory fails closed; no truncation is certified. No arbitrary graph query or operator-supplied SQL. The existing immutable owner-review ledger persists exact required identity decisions against the resulting inventory digest. New inventory pins invalidate stale pre-migration review snapshots. No goal, task, strategy, procedure or external copy is mutated by discovery.

## Cognition owner effect

The existing `OwnerRemediationRequest` accepts `owner=COGNITION`, a reflection ID and its positive expected review version. A fresh exact COGNITION review must select `REAPPRAISE_OR_REBUILD_REQUIRED` for that reflection. Preview proves a complete scoped ancestry chain and an exact withdrawn source of the specified prepared Memory target, either direct evidence or a known model-input/episode/summary dependency of any ancestor. A review by itself is insufficient.

The confirmed owner action changes only a proposed reflection's existing review status to REJECTED, with its normal review version increment. The historical recall revision is acquired exclusively before this change and advanced by the existing deferred trigger on commit. The receipt pins the pre-effect historical revision, while the subsequent revision change makes old reviews stale. Existing governance scope, request, exact principal/approval digest, policy/hold/expiry, prepared identity, current inventory and owner row fences remain mandatory. The same transaction records the metadata-only remediation event, outbox and immutable EVIDENCE_REJECTED receipt. No new authenticated-user event or fabricated user rejection: provenance is the trusted local governance event. The SQL receipt fence independently checks the exact review and resulting owner state including complete exact withdrawn ancestry. Idempotent replay returns history, not another rejection. A fresh review is necessary for the next effect.

No content, confidence, source citation, historical intention status, task or goal is rewritten. Intention proposals tied to rejected or invalid reflection ancestry cannot enter the existing live intention read path. Retention rejection uses the same Cognition review state as an owner evidence rejection, not a new subjective belief, goal or authority. Approved workflow state remains unchanged.

## Read and late-write barriers

Migration 0153 adds a scoped ancestry index and bounded (256 nodes) parent-chain lookup. Live reflection reads validate each ancestor's direct committed model-visible lineage, including existing Memory/episode eligibility. Missing, cross-scope, cyclic, overlong or rejected ancestor fails closed. Superseded historical ancestry is allowed only if its original evidence is still eligible. No semantic inference is performed. New reflection and reflection-backed intention inserts are deferred-checked under the existing historical recall fence against withdrawn or rejected ancestry. The original 35 F7c3d16 triggers remain enabled. Recorded reflection identity and original source/parent IDs are immutable; detaching an ancestor cannot manufacture independent evidence.

The related-reflection edge is intentionally treated conservatively as a dependency even though a repeat link alone is not independent corroboration. A fresh independent proposal may still be authored without linking stale ancestry through the existing Cognition owner. The shared lineage predicate excludes a rejected candidate itself as well as its rejected ancestors, so repeated output selects only a valid parent or starts an independent chain. This deliberately replaces the earlier P2-F16 behavior of masking an invalid parent link while keeping an already-linked descendant eligible. Regression tests cover both fresh inference after Memory retraction and repetition after authenticated administrative rejection of root and non-root reflections. Repeat-parent selection reserves capacity for one new child: a valid 256-node chain remains readable, but only a complete chain shorter than 256 nodes may be selected as its parent. At capacity, the owner selects the newest eligible shorter chain or starts a new independent chain if none exists. The database still rejects overlong ancestry. Regression coverage exercises real cognitive batches at the 255/256/257 boundary. The 256-node chain cap, additional read checks and recursive inventory queries have not been performance-calibrated. Existing approved goal/task/procedure eligibility and recovery paths are not altered.

## Administrative and restoration contracts

Existing commands remain:
```sh
persona-admin memory-owner-remediation-preview < remediation.json
persona-admin memory-owner-remediation-apply --confirm APPROVAL_DIGEST < remediation.json
persona-admin memory-owner-remediation-receipt --request REMEDIATION_UUID
persona-admin memory-governance-checkpoint-v5
persona-admin memory-governance-verify-v5 --expected-sha256 TRUSTED_GOVERNANCE_V5_DIGEST
```

The v5 checkpoint wire format is unchanged; its schema digest now pins the expanded owner/outcome checks, additional functions and enabled ancestry triggers. Independently retained old-schema checkpoints are not interchangeable with post-migration checkpoints: verify backup with matching schema and re-baseline after authorized migration. Startup full-schema checks deny missing or disabled required fences. No startup or execution permission is conferred by a checkpoint.

All ten destructive activation checks and unconditional deferred bundle-consumption denial are unchanged. Overall dependency_closure_complete, owner_effects_verified, external_copies_verified, activation_ready, execution_authorized, erasure_confirmed and propagation_complete remain false.

## Validation and remaining work

Two isolated pure contract tests passed locally (exact contract/test Git blob hashes checked; existing Contract base reproduced). Real PostgreSQL regression added for a three-generation Cognitive chain, dependent intention, goal descendants, cross-goal dependent tasks, independent evidence exclusion from review, new cycle/late link rejection, immutable ancestry, confirmed owner effect, rollback on receipt failure, principal scope, replay, preserved historical content and approved workflow state, startup and checkpoint. No local PostgreSQL/Psycopg/pglast or full checkout; Phase 0 and live Phase 1 CI remain required.

Remaining F7c3d17 work: persisted Conversation evidence remediation (including delivered responses, summaries and nested lineage), additional Cognitive expectations/predictions and independently scoped intention disposition, owner-specific Goal/Task/Procedure evidence revalidation without changing approved objectives, shared publisher/consumer authority, additional graph edges and external/legacy/unrepresented copies, general late result/notification/diagnostic handling and recovery across Background epochs. Full dependency closure and end-to-end physical erasure authorization are intentionally not claimed. F7c4 remains pending.
