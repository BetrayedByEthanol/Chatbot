# P3-F2.3b.2a — Goal dependency gates for new Task and closure admission

Baseline main 30dd5bcf1c08ab857a956d9f902904634b235119; PR #192 merged with [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46952871242) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46952871184) passed. US-046, US-047, US-057, US-098, US-099.

## Scope

New ordinary and recurring Task creation and explicit one-time Goal closure require all reachable root DEPENDS_ON relationships and effective prerequisite achievements to be current. Descendants inherit the root constraint without copying links into the hierarchy. RELATED links do not block. No outgoing dependencies retains existing admission rules. Existing Goal/Task authorization, versions, recurring window/slot policy, and closure evidence/retired-work checks still apply. A MET outcome assessment is independent evidence, not permission to close. WAITING or REASSESSMENT_REQUIRED rejects new admission rather than altering the objective, pausing Goals, cancelling work or rewriting historical evidence.

This is an admission-time gate, not a universal readiness or execution gate. Existing plans, Task reports, confirmations, corrections, local Goal outcome assessment and reopening remain separate. A later source withdrawal or prerequisite reopening does not undo an already recorded completion. Existing Task actionability, Procedure start, operation claim/dispatch/reconciliation, autonomous Goal evaluation and planning draft generation are not yet integrated; their authority boundaries require subsequent slices. No claims of global prevention of dependent execution. The relationship read view remains non-authorizing.

## Transaction contract

Selected persona and command receipt/approval as before. Task graph shared for ordinary Task creation and closure; exclusive for recurring slot creation. Then shared relationship graph fence; read bounded root ancestry and complete active directed dependency graph; acquire the union of ancestry and reachable prerequisite Goal row locks in UUID order (target exclusive, others shared). Reuse the same ancestry helper and source-current dependency projection as the read-only API. Hold graph and row locks until commit. Late Memory scope lock after existing owner writes, recheck all reachable edge/Goal/achievement evidence. Denial rolls back Goal version, Task/slot or closure row, event/outbox and receipt together. No model or tool calls. The Task graph shared fence is new for ordinary admission; independent ordinary creations still share it. No schema migration. No stored certificate or durable readiness flag; every admission recomputes.

## Tests

Update former planning-only fixture to assert closure denied before transitive prerequisite achievement; retain regression that reopening a transitive prerequisite leaves an intermediate local achievement historical and aggregate readiness waiting. New tests: direct and inherited Task gates, unrelated Goal independence, existing work report after reopening, withdrawn relationship approval denies both Task and closure, explicit retirement releases constraint, recurring slot rollback and exact approved retry after prerequisite closure. Local PostgreSQL unavailable; fresh CI required. No Phase 2/3 or deployment gate promotion.
