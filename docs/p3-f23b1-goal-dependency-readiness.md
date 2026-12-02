# P3-F2.3b.1 — Source-current Goal dependency readiness

Baseline main 541514bca5d9b7c138c6806f80aeb63683bd1ba1, PR #191 merged with [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46922201875) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46922201669) passed. US-046, US-047, US-057, US-098. Reuse the independent root relationship graph and existing one-time Goal outcome/closure contracts.

## Readiness semantics

Read the complete bounded active dependency graph (at most 256 links), validate its DAG and traverse every directed DEPENDS_ON edge reachable from the selected root, deduplicating diamonds. RELATED links are not prerequisites. Return exact current relationship revisions and endpoint versions, and each unique prerequisite's local status, current evidence classification, closure and assessment identifiers. A user-confirmed effective achievement may satisfy an explicitly approved prerequisite; do not relabel it independently verified. An assessment of MET, recurring-cycle success, Task completion, or historical ACHIEVED alone cannot satisfy it. Use the existing local lifecycle projection, factored without behavior change, rather than a second achievement predicate.

States: NO_PREREQUISITES (no directed edges and current target origin); SATISFIED (every reachable relationship is source-current and every prerequisite has effective achievement); WAITING (unfinished ACTIVE/PAUSED prerequisite with otherwise current evidence); REASSESSMENT_REQUIRED (withdrawn target origin, stale active edge or endpoint, abandoned prerequisite, or invalidated achievement). Reassessment outranks waiting. Local achievement of an intermediate Goal cannot hide an unfinished or stale transitive prerequisite. Stale active edges remain in the graph until explicit retirement; retirement is a historical graph edit, not automatic resurrection on source withdrawal. This projection does not establish authority from a removed-edge record. No conflict resolution, status rewrites, or inference.

## Transaction and authority

Selected-scope read only. Acquire shared Task graph fence (existing achievement verifier may consult Task evidence), shared relationship graph fence, sorted reachable Goal row locks, then late shared Memory scope fence. Keep all evidence checks inside the same short transaction. No model/tool calls. Return bounded snapshot, not a certificate or grant. A subsequent operation must revalidate at its own authority boundary. dispatch_authorized=false; no execution, closure, Task or strategy gate changes in this slice. No schema migration. Root-only scope matches 2.3a; inherited subgoal constraints and gate integration require explicit lock-order and cancellation/ongoing-work policy. Historical Goal status and actual outcome evidence remain separate from planning readiness.

## Validation

Pure reachability/aggregation, PostgreSQL transitive chain, local MET versus closure, reopening, stale closure and relationship evidence, paused/abandoned prerequisites, related-link exclusion, scoped read, root-only enforcement, read-only replay. Existing lifecycle tests remain unchanged. Local PostgreSQL unavailable; fresh CI required. No formal phase/gate promotion or story reclassification.
