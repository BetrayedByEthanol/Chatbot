# F7c3d15 — Cross-owner disposition and dependency reconciliation

## Baseline and authority

PR #293 merged at `989bb3740f1fc53a68ea6aaa4bca0e39f8484383`; head `d81a44736474a01c0bdd34e3f74f7f76286908fb` passed Phase 0 49126886786 and Phase 1 49126886784; Codex reported no code review findings. The v2.5.1 ownership boundaries and CRA-13 retention principles remain. This increment records review of known dependencies, **not cross-owner execution, completed propagation, or production activation**.

## Exact known dependency inventory

The existing count-only erasure planner remains available unchanged. The new inventory starts with the exact prepared target and its immutable withdrawn source-turn roots, recomputes the original prepared manifest/FK/activation prerequisites, and binds current historical/review/governance revisions. One fixed SQL statement discovers and pins known owner identities, their bounded metadata projections, and count-only uncertainties in the same snapshot. No caller-provided relation selectors, raw content, semantic keys, raw payload export, content hashes, or inferred equivalence.

| Owner | Known surfaces / match basis |
|---|---|
| Memory | Other Memory identities sharing source evidence; unlinked/same-slot candidates and explicit reports/notices; summaries' episodes and patterns, entity links/revisions, experience markers, recall observations and retrieval feedback. Same-slot/shared-source rows are review candidates, not proven copies. |
| Conversation | Withdrawn source turns, directly or explicitly lineage-linked responses, raw lineage, exact summary arrays or legacy sequence ranges, summary jobs, tool/followup rows, linked dialogue threads/referents/acts, delivery offers. |
| Cognition | Jobs with source arrays/episodes/legacy ranges, direct reflections and one-hop related reflections, linked intentions and source-linked prediction/comparison/resolution records. |
| Emotion | Source-linked appraisals and current scoped aggregate version/evidence watermark. No whole-state erasure. |
| Relationship | Source-linked observations and preference-revision event identities; aggregate version/evidence watermark. Current sensitive preference slots without opaque identities are count-only uncertainties. |
| Goal | Direct source/evidence/strategy/selection/status/task-linked goals, one-hop child goals and linked records. Related approved state is not attributed as a copy. |
| Task | Tasks of matched goals or exact source/approval anchors, direct prerequisite edges and outcome/confirmation/priority evidence. |
| Procedure | Linked personalized variants/revisions, publisher-scoped template versions, source/approval/task/variant/step-linked runs, step events and agent authorizations. Shared definitions never authorize destruction of another publisher or consumer's records. |
| Runtime | Known top-level journal/source/response/operation links, exact direct journal events, delivery/outbox/receipt identities, linked operation roots, model dispatch and diagnostic metadata. |
| External | Six obligation placeholders: provider stores, external indexes/caches, exports, backups/replicas/WAL, process buffers and restoration replay. These are not discovered external copies. |

Exact opaque primary/secondary/version identities distinguish equal-count substitutions. Match basis describes direct source, known link, same-slot candidate, legacy range, related state, aggregate or external obligation. Fixed metadata is included only within the domain-separated inventory digest; results expose opaque identities and basis, not raw content. No full recursive or semantic dependency closure; transitive paths outside the fixed expansions, legacy/nested response history, current preference keys, unknown event fields, unrepresented runtime/external copies and aggregate contribution reconstruction remain explicit unresolved obligations. A zero count is not evidence that copies do not exist. Metadata-only pins cannot detect every content-only change with unchanged projected metadata.

Maximum 256 total inventory identities including six external obligations; source roots 1–128; lookahead rejects overflow. Count-only groups are bounded lower bounds. SQL statement and cooperative assessment time limits apply. Materialized anchor CTEs may still scan larger scoped surfaces before output bounding; timeouts fail closed. No pagination or measured production latency in this increment.

## Exact owner review and reconciliation

`CrossOwnerReview` binds the entire prepared target, governance epoch, global inventory digest, one of ten fixed owners, a distinct request ID, expiry, owner approval and dependency assessment references, and a canonical exact decision per identity. Each decision is an owner-appropriate requested disposition plus opaque evidence reference. Missing/extra/duplicate identities fail closed; an empty known owner inventory requires an explicit empty review, not omission of that owner.

Permitted dispositions are preservation with review, shared-evidence reconciliation, recall exclusion required, reappraisal/rebuild required, owner removal/redaction required, cancellation/revalidation required, or external reconciliation/no-copy attestation. Not every disposition is available for every owner. In particular aggregate Emotion/Relationship state can only be preserved or reappraised; approved Goal/Task state cannot be marked for wholesale removal; shared template versions require publisher/consumer reconciliation rather than removal. These are review decisions, not execution instructions or verified outcomes.

Preview requires current manifest, policy, minimum retention age, relevant hold assessment, metadata review and finite expiry, and issues a principal-bound confirmation digest only for exact coverage. Confirmed apply rechecks those boundaries, using the existing governance scope lock and historical SHARE fence, then inserts immutable `memory_cross_owner_reviews` receipt, metadata-only event and outbox atomically. Migration 0151 adds a DB append fence for scope, epoch/policy, expiry, holds, preparation/review/historical pins, policy metadata, unconsumed direct bundle and exact audit event/outbox. Database trigger is a consistency fence, not independent owner authentication. Review command namespace is separate from direct owner/bundle execution. The scoped ledger is bounded to 256 rows; new records fail closed at capacity, while exact historical replays remain available.

One read-only reconciliation selects exactly one current review per owner (ten total), under the same trusted local principal. It recomputes global inventory and compares all prior exact decisions, prepared target/manifest, governance/policy epoch and expiry. Foreign or unavailable reviews deny; missing, duplicate and stale owner reviews are distinct blockers. Any change to projected inventory—including unrelated scope count or aggregate version changes—conservatively invalidates all ten reviews. Same count with another ID invalidates. The historical review remains immutable, exact retry does not refresh it, hold changes invalidate current matching. The single inventory statement is a consistent observation; owner domains not governed by the historical lock can change immediately afterward. No distributed or cross-owner execution lock is claimed.

Even complete known review coverage keeps dependency_closure_complete, owner_effects_verified, external_copies_verified, activation_ready, execution_authorized and erasure_confirmed false. No cross-owner DML, rebuild, cancellation, provider calls, source-body deletion, shared definition mutation, global freeze, or independent owner authorization verification. Direct bundle reviews and cross-owner review attestations are separate; neither replaces the other. All ten prior activation CHECKs and unconditional deferred bundle commit denial remain unchanged.

## CLI and restoration

Trusted local admin configuration, same scope/principal as existing review commands:
```sh
persona-admin memory-cross-owner-inventory < inventory-request.json
persona-admin memory-cross-owner-review-preview < owner-review.json
persona-admin memory-cross-owner-review-apply --confirm APPROVAL_DIGEST < owner-review.json
persona-admin memory-cross-owner-review-receipt --request REVIEW_UUID
persona-admin memory-cross-owner-reconcile < reconciliation.json
```

Reconciliation exit 3 means current coverage mismatch. Exit 0 means matching known review coverage only, never activation permission. JSON command input bounded to 128 KiB, typed fields only.

Governance checkpoint v4 wraps unchanged v3 contract and adds cross-owner review history, typed immutable receipt/event metadata, and new schema and fixed inventory-contract digest. A checkpoint pins historical evidence, not live dependency reconciliation or actual external copy existence. Capture latest governance v4 and Memory v2 pins independently outside restored DB. Preserve previous checkpoint domains; old pins alone are insufficient to establish latest history. Historical receipt/checkpoint read and verification permitted during externally managed quarantine; normal inventory, review and reconciliation denied. Full startup checks new table constraints/trigger presence and definitions; ordinary startup does not require any owner reviews. No matching checkpoint authorizes startup or quarantine release.
```sh
persona-admin memory-governance-checkpoint-v4
persona-admin memory-governance-verify-v4 --expected-sha256 TRUSTED_GOVERNANCE_V4_DIGEST
```

## Validation and remaining work

Two isolated pure contract tests passed locally (exact new contract and test Git blob hashes verified; imported Contract, target and Digest definitions reproduced). Added PostgreSQL regression with actual scoped prepared target and synthetic known Conversation/Memory/Cognition/Emotion/Relationship/Goal/Task/Procedure links, external obligations, runtime deliveries, missing policy and missing decisions, principal/scope denial, same-count substitution, all ten owner reviews, unchanged goal/task/procedure state, immutable historical retry, hold invalidation, bounds, CLI and governance v4 restore drift. PostgreSQL/Psycopg absent locally; exact-head CI required.

Remaining: owner-mediated remediation/effect contracts and late-write fences, full transitive/legacy dependency handling and shared evidence decisions, independent owner/deployment and external-provider/backup evidence, residual metadata remediation, fresh execution authorization and reviewed production activation with final commit-time effect enforcement, restore/startup release and recovery acceptance. No production erasure, propagation claim, F7c4 or Phase 3.5 closure.
