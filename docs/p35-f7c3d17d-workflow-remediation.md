# F7c3d17d — Persisted Goal, Task and Procedure evidence remediation

## Baseline and boundary

PR #298 merged at `d6a9bd33be50457eea6f5fe245ebaad38aeeba62`, reviewed head `b4961945fb95e55a4df43d30e7310fd2cba3cba1`. Both Phase 0 (49285020540) and Phase 1 (49285020591) passed on that head.

This slice extends the existing immutable owner-remediation receipt mechanism to seven evidence identities. It does not change domain ownership, approved objectives, plan/method definitions, historical status, operation outcomes, or execution authority.

| Owner | Exact surface | Typed outcome |
|---|---|---|
| Goal | goal_evidence | GOAL_EVIDENCE_EXCLUDED |
| Goal | goal_assessment | GOAL_ASSESSMENT_EXCLUDED |
| Task | task_outcome | TASK_OUTCOME_EXCLUDED |
| Task | task_confirmation | TASK_CONFIRMATION_EXCLUDED |
| Procedure | run_step_event | STEP_EVENT_EXCLUDED |
| Procedure | procedure_evaluation | PROCEDURE_EVALUATION_EXCLUDED |
| Procedure | procedure_proposal | PROCEDURE_PROPOSAL_EXCLUDED |

Use the unchanged OwnerRemediationRequest wire shape with owner GOAL/TASK/PROCEDURE, exact request/review/object UUIDs and expected_version=0. Only these seven surfaces admit EXCLUDE_FROM_RECALL_REQUIRED for the new owners. Whole goals, strategies, status revisions, task plans, priorities, task dependencies, procedure variants/revisions, templates, runs and agent authorizations cannot be excluded using this command. Version 0/1 describes the immutable exclusion marker, not a workflow object's version. There is no caller-provided content, disposition override, status mutation or deletion authority.

## Exact dependency and transactional contracts

Migration 0156 extends the typed receipt shape, unique scoped exclusion index, receipt trigger and historical revision trigger. The existing coordinator still validates principal, exact owner review, policy/hold/expiry, current scoped inventory, approval digest, locked target row and exclusive historical revision. The receipt is appended with its event/outbox in one transaction. Duplicate and ambiguous surface decisions fail closed. Existing owner outcomes and semantics are unchanged.

The independent database proof follows only fixed represented lineage, scoped to the exact user/persona and withdrawn Memory target:

- Goal reports: own source, scoped obstacle approval and context-referenced report.
- Goal assessments: own source/approval and exact report pins.
- Task reports: own source/approval. User confirmations additionally inherit their exact DONE report.
- Procedure step events: own source/approval, response and contextual guidance response ancestry; confirmation and same-status instruction events inherit the previous qualifying event.
- Procedure evaluations: own source, diagnostic response ancestry, exact step pins and effective step heads at the evaluated run version.
- Procedure adaptation proposals: own source and exact evaluation.

The recursive identity traversal deduplicates cycles and consumes at most 257 distinct identities; overflow denies a proof and blocks new use. Parent association alone is not proof of attribution. Scopes with no withdrawals or workflow exclusion receipts take a cheap eligibility path without ancestry traversal. Existing source-policy predicates remain in force.

## Effective use and late evidence

Existing Goal contextual report/current-evidence, outcome-assessment, Task report/confirmation and Procedure step/evaluation/proposal eligibility gates now honor the durable markers and represented inherited ancestry. A marked assessment remains historical but requires reassessment; dependent Task work cannot treat a marked confirmation as current completion; Procedure guidance and adaptation cannot promote stale step/evaluation evidence. No fallback to older superseded evidence is added. No automatic objective, completion, run, variant or strategy revision is introduced.

Nine deferred guards protect inserts on the seven evidence relations and both assessment/evaluation pin relations. They acquire the existing historical read fence before checking explicit withdrawal or marker ancestry; a late linked insert rolls back rather than resurrecting excluded evidence. Prior direct-source fences, approval and operation guards remain active. New independent evidence remains admissible. Corrective owner actions and approved plan revisions keep their existing contracts.

Cross-owner inventory adds assessments/evaluations/proposals and marker metadata. Governance v5 schema evidence pins the expanded owner constraints, duplicate index, historical trigger, new late-write guards, dependency functions and changed effective-evidence predicates. An old schema digest is not treated as upgraded verification.

## Validation

Added real PostgreSQL regression scenarios for:
- Goal report and inherited assessment exclusion; independent report retained, exact parent-association rejection, scope, principal, idempotency, duplicate prevention, forced rollback, historical revision, late assessment pin rejection.
- Task report and inherited confirmation exclusion; historical USER_CONFIRMED preserved while dependent work loses actionability.
- Procedure step/evaluation/proposal exclusion; preserved run and private method history, stale effective evaluation/proposal, late inherited proposal rollback and disabled-trigger detection.

Added nineteen parameterized contract cases for all seven typed surfaces and rejection of whole-workflow exclusion; adjusted the former unsupported-GOAL command assertion to reject a nonzero exclusion version.

Static readback and delimiter/mapping checks are not execution. Full local PostgreSQL/Psycopg runtime is unavailable; both Phase 0 and Phase 1 must pass on the submitted head.

## Residual obligations

This is evidence-only remediation, not complete closure. Existing effective-source checks remain for approved whole plans, strategy/status/priority decisions, variant/template pins and runtime grants; these are not new persisted exclusion targets. Direct task agent/research completion, recurring child-contribution/agent-completion assessment pins, adaptation decision approval, other derived goal/strategy/diagnostic records, unrepresented transitive copies, external copies and actual erasure/restore release need further separately owned reconciliation. Do not silently convert a historical status into a different status or revoke external effects. All destructive activation and bundle-commit denial guards remain unchanged. Dependency closure, erasure, propagation and execution authorization flags remain false. F7c3d17 and Phase 3.5 remain open.
