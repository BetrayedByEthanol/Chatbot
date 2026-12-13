# F7c3d12 — Deployment retention policy and owner disposition authorization

## Baseline and authority

PR #290 merged at `bc1cca1d1f94cd99bb1d8a8adc2934ccb17b10fc`; head `e6c20796c0e6510b8306e2c661953c6838286c30` passed Phase 0 49065856442 and Phase 1 49065856627; Codex reported no findings. The confirmed v2.5.1 scoped ownership/retention principles and proposed CRA-13 / PPA-US-015, 120, 121 distinguish deployment-specific policy and legal assessment from system implementation. No universal legal retention duration or deployment consent is assumed. Migration 0148 adds governance only; all eight destructive activation CHECKs remain in place.

## Effective scope policy and holds

The trusted local configuration authority records explicit typed metadata commands, using the existing OS/operator trust boundary. One immutable scope anchor serializes policy, hold and owner-review appends; ledger revisions start at 1 and are monotonic within (user_id, instance_id). Each append is an atomic revision/receipt + durable governance event + outbox transaction. Replays are principal- and content-bound, return historical evidence and never reactivate prior review. No external calls under database locks.

| Command | Contract |
|---|---|
| SET_POLICY | Latest explicit deployment/policy/legal assessment, hold inventory and metadata assessment references; BLOCK or ALLOW_EXACT_OWNER_REVIEW; explicit minimum age after pending erasure request recorded; finite timezone-aware validity end; hold inventory reviewed flag; fixed residual metadata policy. |
| PLACE_HOLD | Exact new opaque hold ID, explicit scope-wide (memory_id null) or existing exact Memory ID; basis reference. Holds do not expire automatically. |
| RELEASE_HOLD | Exact active hold ID and unchanged scope/target; separately recorded release basis. Released IDs remain reserved. |
| INVALIDATE_OWNER_APPROVALS | Advance the scope governance epoch with an opaque basis reference, without changing hold/policy state. |

Absent, blocked, expired, wrong prepared policy reference or incomplete hold inventory prevents new owner reviews. Active relevant hold always blocks. A relevant hold change, including release, requires a subsequent fresh policy/hold inventory assessment before new reviews. Every governance revision invalidates all existing owner reviews in that scope, including an unrelated-target hold change. This conservative scope-wide invalidation avoids partial grant revival. Policy references must match the immutable preparation; a new incompatible policy reference requires explicit future preparation/reconciliation, not silent rewriting of historical evidence. Same-reference policy replacement still advances the revision.

Actual deployment review values are not seeded. The minimum age is an explicit gate on a pending-request review, not a general TTL or retention schedule. Holds apply only to this scope; deployment-wide holds must be recorded across affected scopes. No externally verified legal basis, regulatory compliance, user consent, or independently authenticated owner signature is inferred from UUIDs.

## Sensitive residual metadata

Fixed policy fields separately cover idempotency keys, source event keys, source labels, delivery diagnostic text, consumer identifiers and opaque identity reservations. Every class must explicitly be RETAIN_REVIEWED or BLOCK_PENDING_REMEDIATION. Request fingerprints instead require CLEAR_ON_REVIEWED_RETIREMENT or BLOCK_PENDING_REMEDIATION. Any blocking disposition prevents new owner review. Each specific owner review also binds an external metadata review reference. No sensitive value is copied into command JSON, review evidence or governance events. The implementation does not classify, inspect, anonymize, replace or erase the retained strings; independent assessment of their actual content and future handling is still necessary. Opaque references and metadata digests remain private.

## Exact owner review

A review command binds the existing exact MemoryRemovalPlanRequest, scope/principal, current governance epoch, one fixed kind and opaque object ID (candidate origin required for candidate), external owner approval and metadata review references, and a finite expiry no later than policy expiry.

| Kind | Exact object and review prerequisite |
|---|---|
| DIRECT_MEMORY_REMOVE | Exact prepared Memory ID, recomputed manifest and direct owner counts |
| CANDIDATE_ARCHIVE | Exact linked candidate origin/ID, reserved identity, withdrawn source, valid revision lineage, live projection |
| RECEIPT_RETIRE | Exact live Memory write receipt, typed historical result, fingerprint present, retirement-compatible result shape |
| EVENT_RETIRE | Exact direct prepared revision/withdrawn-input event, live replay and no claimed/unbounded deliveries |
| EVENT_CLEAR_PAYLOAD | Separate exact event review, recognized reviewed v1 payload shape, live pre-activation state |
| DELIVERY_RETIRE | Exact delivery ID and consumer binding; pending/retry/deferred/failed, not claimed or processed |
| OUTBOX_RETIRE | Exact outbox ID, direct parent event, undispatched |

All use the existing bounded manifest, review/source/identity and historical watermark checks, fixed incoming FK graph and all eight preactivation guards. Preview is read-only and computes a domain-separated digest of scope, principal, command, effective governance/policy revisions, manifest digest and exact fixed object-metadata digest. Blocked previews have no confirmation digest. The apply transaction locks the governance scope, pending request and historical revision (SHARE), re-reads current evidence and requires exact confirmation before appending an immutable review and audit event/outbox. Database insertion triggers independently serialize against the scope and check monotonic governance revisions, exact hold transitions, current epoch, effective policy/age/expiry, prepared identity/review/historical pins and absence of applicable holds. They are consistency checks, not a database role/authorization system.

Owner check is a separate read-only comparison against original pins. Changed governance, expiry or object metadata blocks it; historical receipt replay stays available and does not renew approval. Object pins are metadata-only, not hashes of raw private values; consumer binding is included within the digest but not exposed. Journal counts and payload shape are bounded; exact object evidence can change after observation. This is not a long-lived execution lock, atomic batch approval or proof every relevant copy has been identified. No code consumes these receipts or sets execution_authorized, erasure_authorized, consumed or erasure_confirmed true. Future execution must aggregate required exact reviews and revalidate at the actual owner transaction/lease boundaries, including intentional predecessor state changes during a multi-step removal. Existing v1 preparation/removal preview contracts and all activation guards remain unchanged.

## CLI workflow

All commands use the existing trusted local `persona-admin` scope/principal configuration. Commands with JSON input accept the fixed typed command, never actor fields or arbitrary relation/action selectors.

```sh
persona-admin retention-governance-show
persona-admin retention-governance-preview < governance-change.json
persona-admin retention-governance-apply --confirm APPROVAL_DIGEST < governance-change.json
persona-admin retention-governance-receipt --request REQUEST_UUID

persona-admin memory-owner-disposition-preview < owner-review.json
persona-admin memory-owner-disposition-apply --confirm APPROVAL_DIGEST < owner-review.json
persona-admin memory-owner-disposition-receipt --request REQUEST_UUID
persona-admin memory-owner-disposition-check --request REQUEST_UUID
```

Check exit 3 means no current match, with structured blockers. The apply command records only the review, not the prospective removal.

## Restoration

Preserve existing v1 and v2 checkpoint formats and digest domains. Capture an additional scoped governance checkpoint (independently protected alongside latest v2) before restore. It pins the exact scope anchor, bounded immutable policy/hold history and owner reviews, validates typed command/receipt digests, revision/hold/approval history and exact governance-event metadata, and pins named governance trigger and constraint definitions. Each ledger is bounded to 256 rows with lookahead; overflow/time budget fails closed. It exposes counts and digests, not stored commands or raw values.

```sh
persona-admin memory-governance-checkpoint
persona-admin memory-governance-verify --expected-sha256 TRUSTED_GOVERNANCE_DIGEST
```

Mismatch exit 3. Both latest independent v2 and governance pins must be reconciled in restore procedure. These reads and exact historical governance/owner receipts remain available during external quarantine. Governance writes and current owner review checks are ordinary admin operations and blocked by quarantine. Startup now requires the new tables and full startup checks include governance trigger/constraint presence/validity; ordinary conversation requires no retention policy. As before, absence of the external quarantine flag cannot prove freshness of a database, and no matching checkpoint releases quarantine or authorizes postactivation startup.

## Validation and residual work

Two isolated pure contract tests passed locally using exact new contract, test and existing removal/restore dependency files verified against Git blob hashes (existing Contract base reproduced). Real PostgreSQL regressions cover missing and mismatched policy, minimum age, incomplete hold inventory, sensitive metadata blocking, scope and exact-target hold/release, hold identity reuse, epoch invalidation, all seven exact owner review kinds, principal/scope and object mismatch, expired review, processed delivery denial, metadata drift, immutable/direct stale append fences, concurrent governance appends, companion checkpoint drift and CLI status. PostgreSQL/Psycopg not available locally; exact-head CI required. Migration is schema-only and no real deployment policy or actual hold is created by default.

Remaining: independent verification of actual deployment policy/hold/owner references; exact full bundle coverage (including non-delivery owners and external copies) and atomic one-time authorization consumption; content-bearing key/source-label/diagnostic remediation where required; bounded authorized owner removal and postactivation restore/startup release. No physical erasure, cross-owner propagation assurance, F7c4 or Phase 3.5 closure. 
