# F7c3d17f — Derived workflow and shared-provenance reconciliation

Baseline: merged PR #300, commit `e876771b677ca8f8a399cb7f3aa2a020f559c9f9`. This increment extends the existing owner-remediation receipt mechanism; it is not a new erasure coordinator.

## Exact remediation contracts

Migration 0158 adds eight evidence-only exclusion surfaces.

| Owner | Surface | Exact identity |
|---|---|---|
| GOAL | strategy_effectiveness | review_id |
| GOAL | goal_learning | learning_id |
| GOAL | goal_contribution | review_id |
| GOAL | goal_plan | review_id |
| GOAL | research_suitability | review_id |
| PROCEDURE | procedure_contribution | review_id |
| PROCEDURE | runtime_branch | decision_id |
| PROCEDURE | template_publication | published_event_id in publisher scope |

All require the existing exact withdrawn-source dependency proof, reviewed disposition, immutable receipt, exclusive historical fence, and idempotent application. Publication identity must resolve to one version in the publisher scope. The existing composite template_version surface remains available for inventory; the publication event alias makes the exclusion target unambiguous without changing the existing receipt shape.

## Derived provenance and consumer behavior

Traversal follows explicit persisted source/approval and current credited review, assessment, learning, contribution, plan, strategy-selection, research, synthesis, evaluation and branch-prefix references. It does not infer a dependency from proximity, a shared goal, or a stale/rejected snapshot entry. Prior decision identities remain historical and are not rewritten. Existing bounded traversal and fail-closed overflow rules apply.

The affected read and execution gates deny stale evidence without deselecting a strategy, deleting a goal, rewriting procedure progress, or authorizing a replacement. Fresh independent evidence and explicit approvals remain possible. Exclusion is not a runtime cancellation.

## Shared publisher/consumer boundary

Shared definitions remain publisher-owned. Currentness resolves the exact template version and its declared leaf component pins, including omitted components as required by the composition contract. Independent versions remain independently eligible. Shared discovery hides ineligible definitions; historical consumer records retain their original pins.

Final shared-use fences lock the relevant publisher historical scopes in sorted order, using NOWAIT rather than waiting while holding consumer locks, and recheck currentness. The existing owner guards and eight additional shared-use deferred triggers cover publication, variant revision, run, agent authorization/result, step evidence, evaluation and branch admission. Corrective step events are not prevented by a stale template. Agent execution rechecks shared provenance at its existing serialized boundary. No foreign private consumer identities are collected or mutated by publisher remediation.

## Verification

- Extend the existing pure contract and guarded runtime mapping cases for all eight outcomes.
- Six PostgreSQL regression scenarios: strategy/learning, contribution/plan and independent reapproval, shared version and component provenance with cross-user consumers and lock contention, runtime branch prefix lineage, research suitability, and method contribution.
- Existing cross-owner synthetic inventory fixture constructs its shared publication before withdrawing the publication source; no database guard is disabled for that fixture.
- Restore schema evidence includes the new receipt constraints, functions and sixteen triggers.
- Local environment does not provide PostgreSQL/psycopg; database execution and the full test suite require CI. Static readback is not proof of migration execution.

## Explicit residual boundaries

No claim of complete dependency closure, propagation, deletion, or erasure authorization. Digest-only/unrepresented provenance, remaining direct goal/status/selection and task-priority authority reconciliation, consumer-local derived copies, publisher fences for all inherited adaptation-chain versions (rather than only the current run's exact root/leaf pins), already-running external work, and external/backup/restore release evidence remain separate work. Cross-scope library reads observe currentness but do not certify downstream copies or an indefinitely valid snapshot. F7c3d17 and Phase 3.5 remain open.
