# F7c3d10 — Content-free event payloads and terminal consumer dispositions

## Baseline and authority

PR #288 merged at `eb02c8fb5a5840133eb3093243526a4a42147ca8`; exact head `907aed027a1577848b3565ba1c8ecb6c5235340d` passed Phase 0 49051032274 and Phase 1 49051032310; Codex reported no findings. Architecture v2.5.1 and the CRA-13 privacy/retention proposals remain the governing boundaries. Migration 0147 extends 0146, without changing its candidate reservation, source withdrawal, replay retirement or prepared Memory fences.

## Payload disposition contract

A journal event has independent replay and payload states. LIVE/PRESENT is the existing contract, including legacy NULL fields. RETIRED/PRESENT excludes replay while retaining the original payload. RETIRED/CLEARED is a separately reserved, irreversible state: both payload and payload_ref are SQL NULL, the original event ID, scoped stream/sequence, event type/schema, source/trust and causal metadata remain, and a separate opaque payload disposition reference is recorded. No replacement payload, semantic fingerprint or reconstructed envelope.

The transition is permitted only from an already retired, exact prepared direct event under READ COMMITTED; the trigger rechecks the reviewed original payload shape in a fresh snapshot after locking the event. Unknown additional keys or inconsistent authoritative identity fields fail closed. No simultaneous retirement/clearing, partial clearing, reversal, or mutation of other retired event fields. The existing LIVE write contract is not a general append-only or privileged SQL access-control implementation; no ordinary application mutation endpoint is added.

| Reviewed schema v1 | Payload keys reviewed | Authoritative identity check |
|---|---|---|
| conversation.user_text.received.v1 | turn_id, conversation_id, sequence, optional input_modality, utterance_id, channel_id, captured_at, capture_time_basis | Exact withdrawn turn/conversation/sequence and authenticated input event |
| memory.record.admitted.v1, memory.record.corrected.v1, memory.record.retracted.v1 | memory_id, version, evidence_turn_id | Exact prepared revision identity, action and source |
| Admin correction and memory.admin.retracted.v1 | memory_id, version, admin_approval_id, approval_sha256, approval_source, expected_version, execution_authorized, evidence_turn_id or prior_source_turn_id | Exact prepared revision, admin approval identity, prior version, application approval source, nonexecution marker and evidence turn |

This checks known keys and selected lineage values, not the validity of every optional field or independent approval. Unknown schemas, candidate conflict events, governance events and transitive references remain separate owner review. Source text, external objects referenced by payload_ref, source labels, keys, receipt fingerprints, delivery error text and backups are not erased by this state. Historical payload absence is not full content erasure. The original source and revision rows remain separate authorities; top-level payload discovery counts are not complete after clearing.

## Terminal nonprocessing

| Existing delivery state | Reserved transition |
|---|---|
| PENDING, RETRY_PENDING, DEFERRED, FAILED | RETIRED only on an exact already retired event, with a separate disposition reference |
| CLAIMED | Denied; reconcile the lease and external work first |
| PROCESSED | Remains PROCESSED; never relabel successful history |
| RETIRED | Immutable; cannot be reclaimed, reset, acknowledged or deleted |

Retirement preserves delivery identity/consumer binding, attempt count, generation, eligibility time and existing diagnostic data. It records the prior state and server retirement time, without setting processed_at, worker or lease. A terminal row is not a successful acknowledgment. Reference distinct from event retirement is a structural requirement, not proof of per-consumer authorization; future owner disposition receipts must bind the exact event/delivery and effective policy.

Undispatched outbox rows may independently record retired_at and retirement_disposition_ref against the retired event; dispatched_at stays NULL. Existing dispatched outbox rows remain dispatched. New terminal rows cannot be inserted, and existing terminal rows cannot be changed or deleted. Both transition guards use the existing event-row SHARE lock against event mutation, preserve original row identities and prohibit writes to retired events outside the exact allowed transition. No lock is held across external work.

Dispatch skips a retired predecessor only when its outbox disposition is recorded. Claim ordering skips a retired predecessor only when that exact consumer delivery is terminal; another consumer's disposition does not unblock it. Existing PROCESSED remains a separate successful terminal state. Backfill continues to exclude retired events, not generate a fabricated delivery. A previously missing delivery or newly subscribed consumer has no claim of historical completeness. A retired event without the corresponding terminal disposition remains an ordering blocker. External/derived owner work and non-delivery readers are not automatically reconciled by these states.

## Historical reads and activation

```sh
persona-admin memory-journal-history --memory MEMORY_UUID --event EVENT_UUID
persona-admin memory-journal-history --memory MEMORY_UUID --event EVENT_UUID --delivery DELIVERY_UUID
```

The existing exact scoped read adds payload state, separate disposition references, reviewed-shape match indicator, RETIRED outbox state and bounded retired delivery counts. The optional exact delivery read returns historical nonprocessing evidence (opaque identity, prior state, server time, disposition ref, attempt/generation), never consumer label, error text or payload. A live or unrelated delivery is denied. Shape match is not permission. All broad erasure, execution and completeness flags remain false.

Three independent named production CHECKs prohibit payload clearing, delivery retirement and outbox retirement. 0146's original replay retirement CHECK remains. Removal and restore v1 require all six audit activation guards. No live apply command, approved per-consumer policy registry or automatic migration activation. Production data remains unchanged; do not drop CHECKs in a deployed database to execute a request.

## Validation and residual work

Four isolated tests passed (two existing F7c3d9 and two new F7c3d10); copied source/test Git blob hashes verified, existing Contract base reproduced. Added PostgreSQL rollback-only fixtures for each independent guard, schema/source/admin lineage, unknown payload keys, partial clearing, retired event immutability, preservation of original source, exact historical nonprocessing, rejection of live and processed delivery transitions, per-consumer and outbox ordering, and restore preflight. Existing activation CHECKs are removed only transactionally on synthetic fixtures, never in production. PostgreSQL/Psycopg unavailable locally; exact-head CI required.

Remaining: effective retention/holds and sensitive-key/source-label/error policy; approved exact per-consumer and outbox receipts; reconciliation of non-delivery consumers and already prepared external work; cross-owner and provider/backup copies; post-activation restoration pins and startup interlock; bounded authorized owner removal transaction. No F7c4 or Phase 3.5 closure.
