# P3.5-F5d — Private-state administration and bounded F5 closure candidate

Base 70ae6bc6e235fb5a513a6beed7bd63e1af29ef19: PR #266 merged; exact-head Phase 0 (48649620305) and Phase 1 (48649620332) succeeded.

## Authority and scope

US-160: reuse the existing authenticated operational_admin_preview / operational_admin_approve / operational_admin_receipt / operational_admin_read fixed application envelope, not a generic owner dispatcher. Primary-user application session, selected Foreground instance and generation, exact request/digest/target/version and 15-minute expiry, transactional owner event/outbox/receipt, denial audit and idempotent readback. Inspection credentials cannot approve. Private content remains separately consented through F1/F2b owner-qualified inspection; target read and preview reveal only scoped metadata (id, version, status, currentness, pending erasure metadata). No label/value/quote/thought/raw prompt is returned by this mutation facade. No new presence activity, execution grant, model pass or synthetic conversation turn.

## Owner actions

- RETRACT_MEMORY: Memory owner CAS from ACTIVE to RETRACTED. Preserve original evidence fields and historical revision, distinct authenticated retraction event and approval link. Historical recall/source eligibility and deferred revision trigger invalidate affected derived reads; no claim of deleting stored copies.
- CORRECT_MEMORY_FROM_TURN: exact newer genuine explicit user report in the authenticated session's conversation and generation, normal-privacy allowlisted grammar, exact existing slot and changed value. Derive replacement/quote/confidence from source using the existing owner; client cannot assert arbitrary facts, supply confidence or reclassify a hypothesis. Reuse Memory amendment transaction with separate administrative command receipt type and exact owner revision link. Late extraction admission fence and historical revision protect stale evidence. General corrections remain on existing owner/conversational paths; no unrestricted free-text edit.
- REJECT_REFLECTION: Cognition owner CAS review_version; PROPOSED -> REJECTED, immutable review evidence. Preserve MODEL_INTERPRETED epistemic status, history and existing linked-intention/Goal-source guards. Rejected proposals no longer enter ordinary eligible proposal list. No automatic rewriting of confirmed Goals, delivered responses or fulfilled actions. F1 metadata and F2b consented private view expose review_version.
- DISMISS_AFFECT: only the current exact tentative estimate at review version 1; immutable dismissal notice advances its review version to 2, candidate-first suppression without fallback to older feelings. Serialize against existing Emotion appraisal writer. Does not overwrite persona mood, historical report, affect expression or infer the opposite feeling. New genuine reports may create new estimates. Historical revision invalidates stale prepared contexts.
- REQUEST_MEMORY_ERASURE: after explicit retraction, persist one pending retention-review request for the exact Memory version. Request receipt reports ERASURE_PENDING, not a new Memory version or physical erasure. No duplicated private content in the request. Original record/source/revisions remain; no erasure engine or worker is added. Further owner actions, backup/derived-copy retention and actual deletion certification need a separately reviewed retention lifecycle; requested version is visible independently of the current Memory head.

Migration 0132 extends existing approval contracts and adds scoped deferred event/target FKs for Memory revisions, Cognitive rejection records and Emotion dismissal/retention evidence. Existing source IDs are genuine sources, not fabricated administrative user messages. Older application approval digests are unchanged. Additive migration; preserve committed provenance on rollback. Private target read is a consistent bounded read-only snapshot and fresh authorization disclosure fence, as in F5c1.

## F5 closure ledger

| Story | Implemented candidate | Remaining evidence / limits |
|---|---|---|
| US-157 | F5b1/b2: authenticated goals, exact approval, pairwise arbitration, bounded evidence, delegated provenance | Integrated admin-origin P0/Background scheduling and UI acceptance |
| US-158 | F5a, F5c1/c2: model/budget configuration, scoped cancellation, safe generic re-admission, registered capability restrictions | Further stable persona configuration (label/profile/role) beyond existing owner primitives, independent individual grant revocation and specialized retry controls |
| US-160 | F5d: consented review, source-bound correction, retraction, rejection, dismissal, pending memory erasure request | Retention processing and physical deletion/derived propagation certification; broad free-text correction, relationship and persistent mood configuration not added |
| US-161 | F5c1/c2: scoped health, leases, reservations, cancellation, capability fencing, bounded retry | Wider operator/global health, individual grant controls, evidence-backed external reconciliation UI, live dispatch/recovery/latency acceptance |

F5 implementation candidate only; not a formal acceptance promotion. F6 can consume the bounded typed contracts, but unresolved authorization/retention/configuration requirements must stay in the residual ledger and be explicitly accepted or addressed before formal F7 closure. No Phase 4 expansion or canonical backlog promotion. Prior F4 resource/token/accounting and E5/E7/cloud-live residuals unchanged. Existing trusted local provisioning/owner APIs remain separate from application consent. No generic mutable permission registry. No automatic purge/denial retention scheduler or public login system.

## Verification

New PostgreSQL integration regressions cover scoped approval and consent separation, exact same-slot correction, no synthesized turns, historical retraction, pending erasure and retained evidence, cognitive intention rejection, candidate-first affect dismissal/new cue, atomic rollback, parallel replay, revocation/generation and malformed authority fields. Local checkout GitHub DNS, PostgreSQL and Psycopg unavailable; exact-head CI/review required. No live model/provider claims. F6 minimal local clients and launcher next only after review, with F5 residuals retained.

### F7c continuation

[F7c administrative residuals](p35-f7c-administrative-closure.md) addresses selected-persona label configuration, individual Procedure AGENT grant withdrawal and trusted external-effect reconciliation. Stable role/purpose/authority, other grants, retention and target evidence are not inferred complete from this candidate.
