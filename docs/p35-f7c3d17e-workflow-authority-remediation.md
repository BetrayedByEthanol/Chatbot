# F7c3d17e — Remaining workflow evidence and execution-authorization reconciliation

## Baseline and scope

PR #299 merged at `73bdfaa26c3100c6a99f44fd89fa079807cc1fa9`. Both Phase 0 (49314342614) and Phase 1 (49314342509) passed on its corrected head `f63bec238762fc55318a4aae3352520553586a4d`.

Migration 0157 adds six typed, scoped exclusions to the existing owner-reviewed immutable receipt contract:

| Owner | Exact surface | Outcome |
|---|---|---|
| Goal | research_authorization | RESEARCH_AUTHORIZATION_EXCLUDED |
| Goal | synthesis_authorization | SYNTHESIS_AUTHORIZATION_EXCLUDED |
| Task | task_agent_completion | AGENT_COMPLETION_EXCLUDED |
| Task | task_research_completion | RESEARCH_COMPLETION_EXCLUDED |
| Procedure | agent_authorization | AGENT_AUTHORIZATION_EXCLUDED |
| Procedure | adaptation_decision | ADAPTATION_DECISION_EXCLUDED |

Research and synthesis exclusions target their immutable approval stage ID, not an arbitrary result-generation selector. All attempts produced by that exact stage inherit its approval; their stored bytes and historical P0 states are retained. Procedure authorization exclusion is an evidence/authority denial, not an automatic Runtime cancel command. An applied adaptation decision retains its original decision and resulting revision. Proposal and decision share a proposal ID but are distinct typed surfaces; one exact decision per reviewed remediation is required. No whole Goal, Task, run, variant or shared definition is deleted, rewritten or implicitly reapproved.

## Exact inherited evidence

The existing bounded (256 distinct identities, 257 for overflow detection), deduplicated ancestry traversal gains fixed, user/persona-scoped edges:

- Common completion identities resolve to the actual USER confirmation, registered Procedure AGENT completion or registered research completion relation.
- Agent completion pins its result-producing authorization and exact step event; research completion pins the exact research stage. Stored prerequisite completion snapshots are traversed for all completion kinds.
- A Procedure authorization inherits the exact prior resume grant, immutable prerequisite completion IDs, Task and Run original approval/source, and step heads as of its approved run version, not later progress. Result-derived step evidence inherits its exact authorization.
- Task-bound research stages inherit the Task plan source and approval; synthesis inherits its pinned reference's research stage. Existing provider, attempt-generation, integrity, TTL and Goal/dependency checks remain mandatory.
- Goal assessments inherit exact independently verified completion IDs and credited recurring occurrence report/confirmation IDs. Historical non-credit occurrences do not block a fresh UNKNOWN assessment.
- An applied adaptation decision inherits its proposal/evaluation; a fresh rejection does not inherit ineligible proposal evidence as positive support. Applied revision currentness respects decision exclusion.

The proof is independently checked against the exact withdrawn Memory target; association with the same Goal, Task, run or variant is insufficient. Existing direct-source policy checks, domain version fences, grant admin withdrawals and prerequisite graph checks remain active. The no-withdrawal/no-marker fast path remains unchanged.

## Execution and persistence boundaries

Owner remediation uses the same preview/confirmation digest, exact review, principal, policy, hold, expiry and scope validation; NOWAIT locks the exact evidence/stage row before the exclusive historical revision fence. Immutable receipt/event/outbox and the existing historical revision bump are atomic. Exclusion marker version 0/1 is not an Operation, Task, Goal or procedure revision.

The existing registered Procedure and research owner predicates now reject excluded or inherited withdrawn approval evidence. P0 claim, actual dispatch, result acceptance and reconciliation keep their existing separate checks. Synthesis uses the existing exact input gate and result predicate. Completed historical enqueue and acceptance receipts remain replayable; replay does not grant another dispatch. A previously completed operation retains its real outcome. No in-flight stop is guaranteed; separately reviewed Runtime cancellation is unchanged.

Fourteen additional deferred insert guards cover the six new owner evidence/stage relations, exact completion prerequisite pins, resume links, Procedure results, research Task grant linkage, research/synthesis result attempts, and strategy result pins. The existing nine guards also use the expanded ancestry. The late fence takes only the shared historical scope lock, never an owner/graph lock or external I/O. It prevents late resurrection but permits fresh independent evidence and explicit correction/reassessment under existing contracts. Invalidation does not mutate prior results, grants, methods or status.

Cross-owner inventory exposes the six exact identities and content-free marker metadata. Governance v5 schema evidence pins the expanded v6 receipt outcome/shape constraints, updated functions and all new trigger definitions; an older schema digest is not treated as upgraded verification.

## Validation

Extended the existing dependency-free contract suite from 7 to 13 exact owner/surface cases (24 driver-free cases in total, including 11 negative whole-object cases), plus 13 driver-dependent runtime mapping/review selection cases. Driver-dependent imports remain inside guarded tests.

Added six PostgreSQL integration scenarios:
1. Agent completion and independent Goal assessment inherit exact Task approval; authorization, completion and assessment exclusions; exact review, rollback, replay, unchanged rows, late result rejection.
2. Research completion and downstream USER confirmation inherit the research stage; historical completion/operation/reference rows unchanged, late result denied.
3. Synthesis inherits reference stage, blocks new admission, preserves historical replay and permits an independent stage in the same Goal.
4. Applied adaptation decision exclusion leaves approved revision and run intact, earlier independent revision eligible, disabled-trigger schema detection.
5. Excluded queued agent grant cannot claim/invoke the executor; explicit Runtime cancellation remains separate.
6. Credited recurring confirmation withdrawal permits a fresh UNKNOWN assessment without changing prior MET history.

Static readback checks are not execution. Local PostgreSQL/Psycopg runtime is unavailable; both CI workflows must validate the submitted head.

## Remaining boundaries

This increment addresses registered Procedure AGENT, Crossref and research-synthesis evidence/approval stages and the specified completion/assessment and adaptation pins. Whole-plan/strategy/status/priority authority reconciliation, broader contribution/strategy-effectiveness/diagnostic records, publisher/consumer versioned evidence, unrepresented transitive copies, unknown provider attempts, external copy/backup/restore reconciliation and actual erasure release remain separate obligations. Existing policy and owner gates remain in force. No destructive activation, closure, propagation, erasure, operation-stop or execution authorization is asserted. F7c3d17 and Phase 3.5 remain open.
