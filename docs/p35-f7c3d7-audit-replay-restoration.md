# F7c3d7 — Audit, journal replay and restoration contracts

## Scope

Build on F7c3d2–6 and v2.5.1/CRA-13: retain necessary non-content lineage subject to an approved deployment policy, not indefinite personal content because it is journaled. No policy period, retention approval, content removal, activation migration or audit certificate. This increment implements bounded read-only audit projection, two existing Memory replay read guards, and an independent metadata restoration comparison. It does not activate a destructive owner transaction.

## Audit disposition and replay

| Surface | Current contract | Future destructive-transition prerequisite |
|---|---|---|
| Memory command receipts | Exact command fingerprint and scoped idempotency key preserve the existing outcome; validated metadata-only historical read | Decide which key reservation and non-content result survive. Never reconstruct deleted command text; retired replay keys must deny command execution, not be treated as unused. |
| Request fingerprints and idempotency keys | Stored non-null; not exported by audit. Hashes of low-entropy inputs and derived keys may remain identifying | Define a reviewed schema/owner transition preserving replay denial without retaining unapproved content or a reversible/guessable fingerprint. Do not blanket-null or replace fingerprints with a constant accepted as a matching command. |
| Linked candidate decision | Origin, UUID, status, target revision/event, source turn/event, historical-only projection | Preserve only approved opaque candidate mapping/decision evidence before removing candidate rows; no approval from this projection, no reconstructed candidate body. Decide whether old candidate ID returns separate historical metadata or denial. |
| Events and delivery | Scoped exact top-level memory_id counts, source and owner lineage, existing transactional ACK and late fences | Review each event schema, payload/ref, source label, idempotency key, consumer retry/diagnostics and nested copies; retain opaque lineage only as policy permits. No generic event payload redaction or replay from historical contents. |
| Other owners, external copies | Separate existing gates and inventory | Independent owner disposition, backup/provider and physical-copy evidence. |

The audit requires an exact pending Memory request/version. Fixed projections limited to 64 per candidate origin and 64 Memory write receipts (with one-row lookahead), plus existing 257 lower-bound journal counts. Validate candidate target revision and read each allowlisted write receipt through existing identity/event/version validation. Inconsistent records and truncation are blockers, never interpreted as absence. A linked candidate's target revision event does not necessarily prove the candidate's original review command (e.g. corroboration or unchanged outcomes). This is not a durable candidate tombstone or a complete copy inventory. No receipt key, request fingerprint, raw journal JSON, candidate/source text or semantic keys exposed. Candidate UUIDs, including deterministic ones, and other metadata are private, not anonymous.

Source events are not renewed authorization: deterministic and model extraction now select NULL instead of the input body for an explicitly withdrawn turn. Deterministic handler skips parsing; model input is ineligible, including a withdrawn pending turn, so it can be acknowledged without waiting for a response. Existing selection/lease checks and late source/historical fences remain. A withdrawal after a source read may still have in-flight buffers/inference; no general consumer or external-provider recall guarantee. Existing exact historical write replay stays unchanged and returns metadata, not new admission. Both candidate approval queries also exclude already-withdrawn source rows before loading candidate text, including previously APPROVED rows. This is deliberately stricter for candidate approval reconstruction; the separate historical audit/write receipt read remains available. Ordinary eligible candidate approval replay is unchanged. No universal replay policy added to the event dispatcher.

## Pre-activation restoration checkpoint

A restored database cannot prove it includes withdrawals created after its snapshot using its own current state alone. Before planned backup/recovery, quiesce writes and capture each relevant scope with trusted local authority. Independently retain the **latest** checkpoint and its canonical domain-separated SHA-256 digest in protected storage outside the restore target. The operator must supply the independently obtained expected digest, not trust a digest from an unverified restored file. The digest is an integrity pin, not a signature, freshness proof or external authority certification.

Checkpoint v1 contains scope, historical revision floor, and six ordered count/metadata digest pins:

- All scoped pending Memory erasure requests and immutable retention review revisions.
- All scoped source withdrawals and preparation receipts.
- Pending parent identity/status/version/source IDs and pending revision identity/status/action/source/event/approval IDs.

Each surface has a hard 256-row bound, deterministic ordering, metadata-only projection, no user text or content fingerprint. Governance approval/manifest digests already describe opaque metadata commands. If a scope exceeds the bound, no checkpoint is issued and no partial verification is accepted; a reviewed scalable checkpoint contract is required. Snapshot is repeatable-read/read-only with bounded SQL and elapsed time checks. Revalidate exact pending chain and retracted PRESENT parent, withdrawal gate, preparation revision/count and both tombstone activation CHECKs. This version deliberately supports only **pre-activation** scopes; future tombstone outcomes require a new version. Capture fails closed on local inconsistency.

Restore verification requires matching explicit scope and separately pinned digest; compares the exact six surface pins and requires current historical revision >= the checkpoint floor. Any missing, changed or additional rows on these surfaces block, even a legitimate newer governance change. Unrelated later historical revision alone is permitted. Additional governance changes require a newly reconciled authoritative checkpoint, never regenerate the expected checkpoint from an untrusted restore to make it pass. Report differing surfaces only, not raw content. Exact matching counts/digests do not certify every referenced payload, manifest content, owner state, trigger, copy or source. No automatic startup interlock or repair: keep target runtime and all workers offline; a positive comparison is only one prerequisite, never startup_authorized or restoration_complete. An incomplete or stale external checkpoint cannot detect omitted later withdrawals. Operator must reconcile missing records from independently authorized durable evidence, not invent or bypass approval.

## CLI

```sh
persona-admin memory-audit-preview --memory MEMORY_UUID --request ERASURE_REQUEST_UUID --version N
persona-admin memory-restore-checkpoint
persona-admin memory-restore-verify --expected-sha256 INDEPENDENT_TRUSTED_DIGEST < checkpoint.json
```

For verification, checkpoint.json is the nested checkpoint object returned by capture, not its response wrapper. A mismatched verification emits its structured report and returns exit code 3; even exit code 0 is not startup authorization. Store both checkpoint and digest securely and verify using the latest independent reference; do not treat normal stdout or logs as approved long-term audit storage. Existing explicit PERSONA_ADMIN_* scope and principal authority, no chat or user-supplied scope. No apply command, background operation or receipt issuance.

## Future activation gates

A later transaction must implement approved candidate decision retention and fingerprint/key retirement with exact denied replay behavior; reconcile journal payload and all consumer paths; verify restored source/tombstone state against durable evidence before startup or delivery; introduce an explicit fail-closed startup interlock for the actual deployment and cross-owner/provider recovery. No deletion, retention certification, restoration completion, or phase closure here.


## Validation

Two isolated typed contract tests passed locally on Pydantic 2.13.5. The three copied source/test Git blob hashes match the feature branch, with the existing Contract base reproduced exactly. Added PostgreSQL regressions cover real pending and prepared identities, exact candidate/write metadata, scope denial and bounds, prior repeatable-read snapshot versus later withdrawal/preparation checkpoint, CLI mismatch/nonmutation, timezone-independent digests, independently advanced historical revision, deferred withdrawn input ACK without parsing or model dispatch, and ordinary approved model replay versus explicit withdrawal denial and historical metadata. Isolated event fixtures use unique unsubscribed consumers and leave no worker operations. PostgreSQL/Psycopg unavailable locally; integration CI is required. No activation, restore repair or production data deletion was performed.
