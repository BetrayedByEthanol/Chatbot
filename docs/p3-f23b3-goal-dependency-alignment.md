# P3-F2.3b.3 — Dependency-aware ALIGN-01 and Background admission

Baseline: main f843f4cc2afa93396a1cf15e8ac608cd04d04261, PR #196 merged. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47463149482) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47463149473) passed. US-047/048/058/099. Technical candidate, not formal Phase 3 acceptance.

## Contract

- ALIGN-01 remains a deterministic owner-read assessment. After existing Task readiness checks, an inherited root dependency that is unfinished yields BLOCKED / GOAL_PREREQUISITE_UNFINISHED; invalid/withdrawn relationship, origin or achievement evidence yields REVIEW / GOAL_DEPENDENCY_REASSESSMENT. The precise Goal-owned state/reason is retained in the dependency snapshot. Unrelated tasks retain their own decision; a blocked/review task alone does not block READY.
- Keep existing ACTIVE ancestry version pins separate from effective ACHIEVED prerequisite pins. Migration 0087 adds nullable JSONB goal_dependency_pins to the per-epoch task-check ledger and extends the reason constraint. New checks store a root-keyed map of state, reason, reachable relationship identities/revisions, prerequisite Goal versions and exact closure/assessment IDs. {} means no outgoing dependencies. NULL is legacy: accepted only for an edge-free current projection with all previous authority checks passing. Never backfill proof.
- A task batch takes shared Task graph and Task row locks, then one relationship graph fence and sorted union of ancestry/prerequisite Goal rows, then late Memory scope; cache projection per root within that transaction. Existing P2 eligibility forbids a cross-Goal personalized Procedure; compatible variants share the Task Goal. P0 still checks both bindings. No change to contribution review, Task priority, strategy or procedure authority.
- Before sealing READY, revalidate every earlier ELIGIBLE distinct Goal's exact ancestry and dependency pins and current evidence under the Task/relationship/Goal/Memory fences. A stale eligible result prevents certification under the existing SOURCE_UNVERIFIED/BLOCKED recovery contract; earlier BLOCKED/REVIEW rows are historical and never grant execution. New epochs can re-evaluate them.
- Producer selection is advisory. New P2 enqueue uses the existing shared AGENT gate and late Memory fence after resource locks; dependency denial rolls back the operation and receipt. Claim and pre-tool dispatch also compare current dependency pins with the exact eligible ledger row. A different but now satisfied snapshot requires fresh alignment. No new P2 permission, capacity budget, tool or model inference. Existing stage-only consent, P1 enqueue, completion and historical reconciliation semantics remain unchanged.
- Old READY rows remain historical; a stale dependent task cannot use them for new execution. No automatic recertification, cancellation, reapproval or rewrite of a goal/task/run. All locks remain transaction-local. Post-dispatch changes do not erase actual invocation evidence.

## Verification

PostgreSQL regressions: transitive waiting vs reassessment vs satisfaction with unrelated task execution; evidence withdrawal and prerequisite version change between scan and seal; stale prerequisite evidence/version/legacy NULL at P2 enqueue; separate-connection Memory expiry during enqueue after early gate; satisfied-but-changed pins before claim and dispatch; unchanged dependency and legacy no-dependency success. Prior PR #196 P2 claim/dispatch revocation tests remain unchanged. Version-bump and legacy-ledger fixtures intentionally simulate committed revision/upgrade state while keeping the selected epoch fixed. Local PostgreSQL execution has not been performed; CI and independent review required. New migration must run before upgraded runtime. No formal acceptance or story reclassification.

## Remaining scope

P3-F3 strategy selection/competing goals is next after this candidate passes CI and review. General model-generated strategies, conflict arbitration and broader tool capability are separate. The existing final certificate seal reads all eligible distinct Goals; no new model calls but lock footprint scales with that set. Measure on larger personas before widening supported graph bounds.

## Merge checkpoint

PR #197 merged at fe8ca8e4ba34423719e56889eca644958e59a3fc after [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47467370674) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47467370673) passed. This closes the registered execution dependency boundary, not formal Phase 3 acceptance.
