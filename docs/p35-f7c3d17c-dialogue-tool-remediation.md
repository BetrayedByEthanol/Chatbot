# F7c3d17c — Persisted dialogue-state and tool-followup evidence remediation

## Baseline and boundary

PR #297 merged at `b3da7f377263f9e65a5aa70278f218ae34aa34ff`. Extend F7c3d17b's exact reviewed owner-remediation receipt mechanism. No new persistence owner, destructive permission, task/procedure cancellation, tool operation success claim or restoration release is introduced.

| Owner | Surface | Outcome |
|---|---|---|
| Conversation | thread | THREAD_EXCLUDED |
| Conversation | referent | REFERENT_EXCLUDED |
| Conversation | pending_act | PENDING_ACT_EXCLUDED |
| Conversation | tool_call (including its result attempts) | TOOL_CALL_EXCLUDED |
| Conversation | followup (delivered copy) | FOLLOWUP_EXCLUDED |

The immutable receipt is the authoritative monotonic marker. Use the existing OwnerRemediationRequest (owner CONVERSATION, exact review/object/request IDs, exclusion version zero). The exact review must select just one matching surface with EXCLUDE_FROM_RECALL_REQUIRED. A tool call and its follow-up intentionally share an ID; distinct typed outcomes and the scoped unique index distinguish them. A review containing both exclusions for the same ID is ambiguous and rejected. Record separate current reviews/receipts. No new caller-selected SQL, content, status, or mutation fields.

## Exact provenance and owner invariants

Migration 0155 extends the current receipt checks and independently proves known withdrawals against the target memory and user/persona scope. Thread proof includes origin, latest linked turn, explicit turn links, next-action source, and known auto-signal response/root dependencies. A referent requires its own direct source; a pending act requires its source response ancestry or resolution turn. Parent association alone is a review obligation, not independent proof for a child receipt. Tool-call proof is the original request turn; delivered-followup proof includes request and delivery anchor. Result attempts are scoped by the call's operation link; terminal operation and delivery history are not rewritten.

Owner review, governance policy/hold/expiry, principal, confirmation digest, exact row lock, immutable event/outbox, historical revision, idempotency and duplicate guard remain enforced. The new Conversation surfaces also advance the existing affected conversation revision atomically with the receipt (no content change). This rejects previously assembled contexts even if the independent thread title's original source remains eligible. The trigger takes a NOWAIT conversation lock; conflicting writers cause rollback, not a blocking lock-order inversion. All other owner outcomes preserve their previous revision semantics.

## Read and write gates

- Current dialogue views omit marked threads/acts/referents, and suppress child metadata while their thread is excluded. A marked pending act cannot supply a next-action label. Historical focus, status, IDs and text remain stored; an excluded focus is not returned as active focus. Exact thread refocus is denied.
- Tool request reuse, worker payload/result admission, terminal success content, follow-up reconciliation, preparation and acknowledgement recheck scoped eligibility. Delivered follow-up replay uses the eligible projection, which checks both typed markers and both source turns. Read-only work already in flight is not promised stopped; its late result is fenced. Ordinary suppression/reconciliation does not rewrite a historical delivery.
- Raw foreground and summary input selection use the eligible follow-up projection; historical chronology queries remain based on stored delivery facts. Existing withdrawn-source and response/summary/episode gates remain in force.
- Deferred constraints guard new thread/link/referent/act/tool-call/result/follow-up evidence, relevant thread/act/call updates, exact withdrawn ancestry, excluded parent/source and duplicate pending-act derivation. They share the existing historical fence. Ordinary attention demotion and explicit act cancellation do not become evidence re-admission.
- Inventory includes marker state and next-action provenance. Governance v5 schema evidence includes new outcome shapes, guards, helpers and eligible view definitions; prior schema digest is not treated as an upgraded verification. No startup or restoration release is authorized by the checkpoint itself.

## Validation

Isolated local checks: 14 passed (exact committed conversation_retention.py Git blob `3d4f070b300baa2a15e568ca7e31118035860f0d`; AST-executed actual mapping/planning logic with database/fence/error dependencies stubbed). These are not database tests. Static migration review checked balanced delimiters and seven new deferred guard names, not PostgreSQL syntax or execution.

Added integration cases in `tests/test_p35_f7c3d17c_dialogue_tool_remediation.py`: exact reviewed thread, referent and pending-act effects, parent-association rejection, independent topic/ref preservation, principal/scope and duplicate guards, forced receipt rollback, historical and conversation revision advancement, stale prepared context, forbidden refocus and late linked writes, startup trigger verification; READY versus DELIVERED tool calls, separate shared-ID outcomes, historical result/delivery preservation, replay/admission denial and late result/follow-up rejection. Also checks ambiguous surface selection.

PostgreSQL and full repository runtime are unavailable locally. Both Phase 0 PostgreSQL contracts and Phase 1 live acceptance must pass on the exact PR head before merge.

## Residual obligations

Only represented scoped lineage is proven. Intent-signal records themselves, unrepresented/semantic transitive copies, older derived responses that did not record an exact dialogue identity, broader Cognitive/Goal/Task/Procedure evidence revalidation, non-conversation tool/provider data, audio, external copies, background recovery and actual erasure/restore release are not complete. All destructive activation guards and bundle commit denial remain unchanged. Dependency closure, erasure, propagation and execution authorization flags remain false. F7c3d17 and Phase 3.5 remain open.
