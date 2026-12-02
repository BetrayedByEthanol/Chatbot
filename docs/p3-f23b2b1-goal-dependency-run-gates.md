# P3-F2.3b.2b.1 — Dependency-aware Task readiness and Procedure start/resume

Baseline main 16d1cd46cb3220459dfdc952529799c048e507f0; PR #193 merged with [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46980470585) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46980470586) passed. US-046, US-047, US-054, US-057, US-098, US-099.

## Scope

Readiness of previously admitted PLANNED Tasks inherits the currently active root dependency graph, including transitive prerequisites. Expose GOAL_PREREQUISITE_UNFINISHED or GOAL_PREREQUISITE_REQUIRES_REASSESSMENT in blockers; never reinterpret an independent Task completion as invalid solely because its Goal's prerequisite was reopened. Existing task-specific evidence/reassessment and priority semantics remain unchanged.

Starting a new Procedure run and explicitly resuming a paused run must revalidate every applicable root dependency. Both Task and personalized variant Goal bindings matter, even when they refer to distinct roots; a variant-only run is not exempt. Unbound procedures retain existing behavior. Existing Task, strategy, run evidence, status, step and recurring window gates are not replaced. This increment adds the Goal dependency check to existing start/resume gates, not a general redesign of those gates. A failed typed admission rolls back all owner writes and receipt. Confirmed conversational resumption uses the same owner path with a savepoint; a dependency denial leaves the run paused and returns an explanatory response instead of losing the user turn.

## Transaction

Existing selected persona and command approval. Shared Task graph fence before Task/Run locks, then shared relationship graph fence and the union of all bound Goal ancestries and reachable prerequisite roots locked in stable UUID order. Shared Goal locks are sufficient: Task readiness is read-only and Procedure writes do not mutate Goal rows. The shared helper validates observed ancestry after acquiring locks. Hold through commit. For start/resume check all dependency evidence under the existing late shared Memory fence; rollback on denial. Task list acquires the late Memory fence before projection. No model/tool calls under these locks. Separate completion evidence from planning eligibility and historical outcomes. No schema migration.

## Limitations and follow-up

Existing running operations, tool claim/dispatch, ALIGN certificates, delivery-time guided step instruction advancement, recurring proposal generation and autonomous Goal evaluation remain separate boundaries. This slice is not universal prevention of dependent execution. Historical reports, confirmation, correction, pause/cancel and local achievement remain independent. No automatic cancellation or rollback of external effects. Subsequent execution admission must use fresh evidence, not the planning projection or a cached prerequisite version. Guidance following successful resumption uses the prior existing delivery contract; changes after commit require subsequent work-boundary checks.

## Validation

Tests cover planned versus completed Task views, inherited root constraint after plan admission, satisfaction and withdrawal, denied start/receipt rollback, replay, reopened prerequisite blocks resume, variant-only and dual-bound roots, conversational denial preserves paused run, successful resumption after satisfaction. Fresh CI required; local PostgreSQL unavailable. No formal phase/gate promotion or story reclassification.
