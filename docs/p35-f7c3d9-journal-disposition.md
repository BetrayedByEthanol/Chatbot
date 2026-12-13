# F7c3d9 — Candidate identity retirement and journal replay disposition

## Baseline and authority

PR #287 merged at `17933415629393e56c33759371cb6c155a32756a`; exact head `2bcc3375c38693df620496a7b6d82b21db4db14e` passed Phase 0 49044618825 and Phase 1 49044618889; Codex reported no findings. Architecture v2.5.1 and the proposed CRA-13 privacy/retention contract remain the boundaries. This slice adds identity reservation, replay exclusion and exact historical inspection, not authorization for retention, event redaction, live journal retirement or physical removal.

## Candidate identity reservation

Migration 0146 backfills only the existing candidate UUID, origin and owner scope into `memory_candidate_identities`, under a candidate-write-excluding migration lock. Both candidate tables reserve their IDs through AFTER INSERT in the same transaction. An ordinary duplicate source INSERT ... ON CONFLICT DO NOTHING does not reserve a second ID. The unique (origin,candidate_id) tuple persists independently of the content row and rejects recreation even in another scope or from an older MVCC snapshot. Existing candidate ID/scope is immutable; archive metadata must reference the exact reserved scope. Original approval, prepared-copy and withdrawn-source gates remain unchanged.

Reservation is intentionally conservative: all existing and new opaque IDs are reserved, including unlinked candidates. These UUIDs may be derived from private source/slot information and are not anonymous. No decision to retain them indefinitely is implied; a future approved whole-instance/identity-retention policy must account for the immutable registry. This backfill is one migration transaction; benchmark migration duration, storage, and locks on target-size datasets with writers quiesced. No new semantic hash, content snapshot, or application mutation endpoint is introduced.

## Journal replay versus content disposition

| Reviewed direct event | Existing lineage | Future payload disposition to review |
|---|---|---|
| conversation.user_text.received.v1 | Exact input event of a source turn withdrawn for the prepared target; authenticated origin | Turn/conversation/sequence; optional voice/channel/utterance/capture metadata. Not the raw turn body. |
| memory.record.admitted.v1 | ADMIT revision event | Memory/version and evidence turn refs; source and correlation metadata. |
| memory.record.corrected.v1 | CORRECT revision event | Memory/version and evidence or admin detail; review independent approval provenance. |
| memory.record.retracted.v1, memory.admin.retracted.v1 | RETRACT revision event | Memory/version, prior evidence and admin approval detail as applicable. |
| Other events, including candidate conflicts and governance | Not eligible for this direct disposition | Separate schema/owner review; top-level memory_id counts are discovery only. |

All reviewed direct events must have schema_version 1 and exact scoped authoritative links; no arbitrary payload search constitutes retirement authority. A source may be shared or withdrawn for another identity: do not infer direct authorization from transitive reference. The exact source and prepared owner gates are prerequisites, not proof all related copies may be removed.

The events table reserves LIVE/RETIRED, target UUID and opaque disposition reference. A named CHECK enforces LIVE in production. A future transition would require existing exact prepared lineage, unchanged original event columns, READ COMMITTED and no CLAIMED delivery (even expired). The trigger prevents subsequent mutation or deletion of retired events. Retirement is not payload deletion: payload, payload_ref, source label, source event key, idempotency key and delivery diagnostics remain untouched. No apply entrypoint or approval receipt.

| Delivery path | Reserved retired-event behavior |
|---|---|
| Outbox fanout | Excluded, not marked dispatched. Existing undispatched predecessor still blocks its stream. |
| Claim/reclaim, deferred resume | Excluded, not claimed; existing nonprocessed predecessor still blocks that consumer stream. |
| Explicit subscription backfill | Excluded, no new delivery created; no proof of historical completeness for a late subscriber. |
| DB-only handler | Live event required before loading envelope; row SHARE lock through owner transaction and ACK. |
| Specialized Memory model, summary, cognition, affect/Memory deferred scans | Live event filter in identified readers; no new authority inferred. |
| Direct DB delivery/outbox writes | Existing row SHARE gate prevents mutation/deletion/insert for a retired event, even with an older writer. |

Transition takes an event row lock; delivery/outbox writers lock the event for SHARE before their write. The transition checks claimed status in fresh READ COMMITTED; external operation reconciliation and process quiescence remain required. Do not hold locks across model/network execution. A retirement racing with old claim/dispatch selection can fail closed with a database error, not imply success. No general consumer terminal skip status, no fake PROCESSED acknowledgment, no stream reset. The conservative block may halt a stream until an approved per-consumer disposition exists; unrelated streams retain normal progress. Direct event reads outside delivery, caches and already prepared operation/model data remain separate owner review obligations. The reserved journal state is not a universal payload access control.

## Historical inspection

```sh
persona-admin memory-journal-history --memory MEMORY_UUID --event EVENT_UUID
```

Uses existing trusted local scope and read-only REPEATABLE READ transaction. Returns fixed event identity/type/sequence/schema, LIVE/RETIRED, disposition reference, presence booleans for payload/ref/key, outbox state and at most 257 delivery metadata statuses (256 + one lookahead) as counts only. No raw event payload, source labels, key text, consumer labels or diagnostics. Unknown lineage/scope denied; inconsistent shape fails closed; truncation is a lower bound, never completeness. Historical output is not an EventEnvelope and never authorizes replay, retirement or erasure.

Removal and restoration v1 now verify the additional journal activation CHECK; six-surface checkpoint format unchanged. Post-activation restore must pin independently retained candidate reservations and retired journal/receipt dispositions, verify all appropriate guards/owner data, and enforce startup interlock. Current v1 cannot certify restored retired rows.

## Validation and residual work

Two isolated pure contract tests passed locally (Pydantic 2.13.5, exact source/test Git blob hashes and reproduced existing Contract base). Added real PostgreSQL regressions for both candidate origins, ordinary duplicate behavior, reservation immutability, exact recreation and cross-scope reuse denial, real older snapshot versus later committed reservation; scoped journal history and CLI, disabled activation, direct lineage and restoration guard checks, rollback-only retirement with claimed-delivery denial, no claim/fanout/backfill/resume/ACK/delete, same-stream ordering and independent-stream progress. Synthetic unlinked candidate removal and rollback-only journal fixtures do not authorize actual deletion. PostgreSQL/Psycopg absent locally; exact-head CI required. Migration and new event-row lock overhead require target measurements.

Remaining: approved retention/holds and sensitive-key policy; per-schema content-free payload and source-label/ref shapes; terminal per-consumer disposition without false ACK, direct/non-delivery and derived consumers; operation/provider/backup copies; approved owner deletion transaction, post-activation restoration and startup interlock. No F7c4 or Phase 3.5 closure. No production data erased.
