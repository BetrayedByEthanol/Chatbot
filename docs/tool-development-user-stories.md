# TDEV — Supplemental capability-development user stories

**Status:** Proposed, unimplemented extension to the 22 November 2026 reconciled 124-story baseline. IDs 125–144 are proposed new IDs, not approved canonical rows. This preserves current matrix/roadmap totals and historical closure evidence until explicit adoption. See [TDEV amendment](tool-development-amendment.md). Includes the earlier methodology stories 125–134 to prevent an orphaned ID range and dependency gaps; the requested 135–144 are retained verbatim as titles. No existing requirement is superseded.

Phase indicates architectural dependency class, not a retroactive historical exit gate. Phase 0/1-class prerequisites and Phase 3-class methodology are delivered before new P4-F3 execution; evidence captured from first slice, evaluated in Phase 6. P0/P1 priority is within phase, not MVP. All implementation statuses are **Not assessed for new criteria / planned**; existing partial foundations are mapped, not counted as new implementation.

## Proposed phase allocation

| Phase | Additional proposed stories |
|---|---:|
| 0 | 3 |
| 1 | 0 |
| 2 | 0 |
| 3 | 7 |
| 4 | 8 |
| 5 | 0 |
| 6 | 2 |
| Total | 20 |

## Stories

### PPA-US-125 — Define development scope, requirements and acceptance criteria

**Phase:** 3 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Goal / Task + Procedure · **Implementation:** Not assessed (new criteria)

As a persona user, I want development to begin with a bounded objective and measurable criteria, so that the persona builds what is useful rather than inventing requirements.

**Acceptance criteria**
1. Record approved objective, scope/non-goals, inputs/outputs, authority, privacy, constraints, budgets and criteria before implementation.
2. Trivial work uses a concise assessment; consequential missing requirements block or trigger research/clarification.
3. Criteria are versioned; repair cannot weaken them without owner acceptance.

**Source trace / reuse:** TDEV-01 §3; US-048, 068

### PPA-US-126 — Evaluate alternative capability implementations

**Phase:** 3 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Goal / Task + Procedure · **Implementation:** Not assessed (new criteria)

As a persona user, I want the persona to compare existing capabilities, skills, libraries and integrations before writing new code, so that unnecessary tools are avoided.

**Acceptance criteria**
1. Compare reuse, procedures/skills, domain features, libraries, integration and generated code as applicable.
2. Record accepted and rejected alternatives with evidence, suitability, risk and expected utility; reuse clock.now.v1 for an ordinary time request.
3. Proactive opportunity handling remains conditional on DEC-05 adoption.

**Source trace / reuse:** TDEV-01 §§2–3; US-059, 109

### PPA-US-127 — Design capability interfaces and persistence

**Phase:** 3 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Procedure + affected domain · **Implementation:** Not assessed (new criteria)

As a developer, I want a reviewed implementation design before coding, so that interfaces and state ownership remain reliable.

**Acceptance criteria**
1. Design typed input/output, effects, dependencies, storage and recovery contracts appropriate to complexity.
2. Stateful authoritative updates use owner APIs; isolated tool-local persistence cannot replace PostgreSQL.
3. Reject a design with unresolved consequential ownership or security requirements.

**Source trace / reuse:** TDEV-01 §§3,5; US-010, 137

### PPA-US-128 — Decompose development into dependent tasks

**Phase:** 3 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Goal / Task + Procedure · **Implementation:** Not assessed (new criteria)

As a persona user, I want complex work refined into phases, features and measurable tasks without unnecessary planning for trivial work.

**Acceptance criteria**
1. Recursive progressive decomposition reaches actionable tasks with prerequisites, executor, budget and verification; phases/features are existing goal/subgoal views.
2. Maintain dependency DAG, bounded depth/breadth/repair cycles and hierarchical criteria; stop or defer when sufficiency cannot be reached.
3. Persist accepted decisions, milestones and evidence across restart; refine later branches without changing approved objectives.

**Source trace / reuse:** TDEV-01 §3 DEV-01–08; US-047, 048, 099

### PPA-US-129 — Define task-level executor requirements

**Phase:** 3 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Goal / Task + Execution · **Implementation:** Not assessed (new criteria)

As a developer, I want each work item to identify the capabilities required to execute and verify it, so that planning does not hard-code a model.

**Acceptance criteria**
1. Task records required capability, privacy, limits, test method and available executor eligibility.
2. Unsupported or unapproved executor leaves the task nonactionable; deterministic verification is separate from code generation.
3. Actual dispatch uses US-136 and existing scheduler.

**Source trace / reuse:** TDEV-01 §4; US-096, 136

### PPA-US-130 — Generate executable tools and declarative skills

**Phase:** 4 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Execution / Tool Gateway + Procedure · **Implementation:** Not assessed (new criteria)

As a persona user, I want approved development to produce reusable capability artifacts safely.

**Acceptance criteria**
1. Generate versioned inert artifacts in a scoped workspace; code execution only via authorized bounded sandbox.
2. Skill artifacts declare applicability and allowed capabilities and cannot grant authority or execute embedded arbitrary instructions.
3. No host writes, installs or network/secret access outside approved scope; checkpoint accepted artifacts.

**Source trace / reuse:** TDEV-01 §§2–3,5; US-068

### PPA-US-131 — Execute automated capability verification

**Phase:** 4 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Execution + Evaluation · **Implementation:** Not assessed (new criteria)

As a persona user, I want tools verified against predefined criteria rather than accepted on the model's claim.

**Acceptance criteria**
1. Run applicable deterministic functional, negative, integration, security, persistence and resource tests against exact artifact version.
2. Record outcomes and test evidence; failing/unknown criteria prevent registration.
3. Test simple clock fixture with fixed UTC instant, invalid zone, DST and offline requirements; no actual clock recreation required.

**Source trace / reuse:** TDEV-01 §§3,7; US-048, 082

### PPA-US-132 — Diagnose failures and perform bounded repairs

**Phase:** 4 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Procedure + Goal / Task + Execution · **Implementation:** Not assessed (new criteria)

As a persona user, I want the persona to repair defects without endless retries or silently weakening requirements.

**Acceptance criteria**
1. Classify likely failure source, retain evidence, propose smallest repair and re-run affected/regression tests.
2. Enforce attempt/time/spend limits; reassess solution or executor on material evidence.
3. Exhausted or uncertain work remains blocked/failed with checkpoint; no false success.

**Source trace / reuse:** TDEV-01 §§3–4; US-056

### PPA-US-133 — Register and version validated capabilities

**Phase:** 4 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Tool Gateway + Authorization · **Implementation:** Not assessed (new criteria)

As an operator, I want only exact validated and authorized versions discoverable and eligible for use.

**Acceptance criteria**
1. Validate immutable manifest, artifact/dependency hashes, schemas, scope, effects, review and permission before registration/enablement.
2. Separate registration and invocation authorization; generated artifacts stay inert until approved.
3. Dispatch validates exact eligible version, input/output, current grant, resource reservation and effect reconciliation; unregistered/tampered/disabled versions fail closed.

**Source trace / reuse:** TDEV-01 §7; US-009, 010, 068

### PPA-US-134 — Maintain, upgrade, roll back and retire capabilities

**Phase:** 6 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Tool Gateway + Evaluation · **Implementation:** Not assessed (new criteria)

As a persona user, I want unreliable or unnecessary tools safely replaced or retired without losing history.

**Acceptance criteria**
1. Version changes require compatible reviewed tests, ownership and migration assessment; existing runs pin version.
2. Disable/retire prevents new dispatch; rollback selects only a compatible approved version and handles data recovery separately.
3. Evaluate measured usefulness and maintenance cost; preserve audit, retention and deletion obligations.

**Source trace / reuse:** TDEV-01 §§7–8; US-089

### PPA-US-135 — Evaluate implementation alternatives based on quality, cost and complexity

**Phase:** 3 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Goal / Task + Procedure · **Implementation:** Not assessed (new criteria)

As a persona user, I want a suitable implementation selected based on expected quality, total cost and complexity rather than a fixed preference.

**Acceptance criteria**
1. Compare quality floor, privacy, reliability, expected implementation/repair/runtime costs, dependencies and task complexity among feasible solutions.
2. Trivial utility favors simple adequate implementation; complex work can justify stronger technology or research.
3. Record rationale and assumptions; revisit only with material new evidence. Distinct from US-126's solution inventory.

**Source trace / reuse:** TDEV-02 §4; US-126, 109

### PPA-US-136 — Dynamically select and escalate development executors

**Phase:** 4 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Execution / Model and Tool Gateway · **Implementation:** Not assessed (new criteria)

As a developer, I want each task routed to an eligible executor, so that simple work stays cheap and difficult work receives adequate support.

**Acceptance criteria**
1. Filter by required capabilities, data policy, provider allowlist, authorization, budget and resource availability before ranking main LLM, local coder, approved API, deterministic runner or human review.
2. Simple code avoids unnecessary specialist loading or paid calls; complex work can start with stronger executor; local is not always cheaper.
3. Record estimates and measured outcomes; bounded escalation reauthorizes/reserves each attempt and never bypasses quality or privacy gates.

**Source trace / reuse:** TDEV-02 §4; US-096, 129, 141

### PPA-US-137 — Select appropriate persistence technology

**Phase:** 3 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Procedure + affected data domain · **Implementation:** Not assessed (new criteria)

As a developer, I want persistence chosen according to actual requirements, so that a stateless utility does not need a database and isolated state does not corrupt persona state.

**Acceptance criteria**
1. Compare stateless/temp/cache, JSON/SQLite, PostgreSQL, object storage and derived index only as relevant.
2. Record data purpose, ownership, schema/version, scope, concurrency, quotas, retention/deletion and recovery; SQLite allowed only for scoped non-authoritative tool data.
3. Tests cover no unnecessary persistence, restart durability, isolation and owner-validated authoritative updates.

**Source trace / reuse:** TDEV-03 §5; US-127, 015

### PPA-US-138 — Provision authorized development infrastructure

**Phase:** 4 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Execution + Authorization / Infrastructure · **Implementation:** Not assessed (new criteria)

As an operator, I want tools to allocate only explicitly permitted infrastructure, so that development cannot compromise the host or create unauthorized costs.

**Acceptance criteria**
1. Check scoped permission for dependencies, model downloads, filesystem/storage, containers, network/ports, secrets and external services; fail closed if isolation unavailable.
2. Authorized SQLite workspace can be created without fresh approval when covered; unapproved container or external DB request is blocked.
3. Enforce quotas, nonprivileged isolation, dependency provenance, cleanup/recovery and no host Docker socket or arbitrary platform credentials.

**Source trace / reuse:** TDEV-03 §5; US-009, 139

### PPA-US-139 — Configure per-persona development permissions

**Phase:** 0 · **Priority:** P0 · **Authority:** Proposed · **Owner:** Authorization / Shared Infrastructure · **Implementation:** Not assessed (new criteria)

As a persona user, I want bounded standing grants so that authorized development can proceed while I am absent without implicit privilege escalation.

**Acceptance criteria**
1. Authenticated versioned grants specify instance/purpose, actions/effects, providers, data/workspace, expiry, revocation and approval source; default deny.
2. Development, execution, persistence, spend, registration and actual use are distinct scopes; user cannot exceed operator policy.
3. Existing single-next-epoch approvals remain unchanged; new standing-grant use requires explicit adoption, fresh owner/epoch/operation validation and revocation tests.

**Source trace / reuse:** TDEV-04 §6; US-009, 061, 068

### PPA-US-140 — Configure token, monetary and compute budgets

**Phase:** 0 · **Priority:** P0 · **Authority:** Proposed · **Owner:** Execution + Authorization · **Implementation:** Not assessed (new criteria)

As a persona user, I want to cap resource usage so that autonomous development cannot generate unexpected costs.

**Acceptance criteria**
1. Support scoped input/output/API token, monetary/currency, compute/GPU, VRAM, disk, wall time, concurrency and repair limits; all applicable hard caps enforced.
2. No default paid spend; budget does not grant data disclosure or tool permissions; operator ceilings and P0 reserve prevail.
3. Conservative priced maximum required under hard cost cap; unknown/unbounded cost is blocked.

**Source trace / reuse:** TDEV-04 §6; US-008, 096

### PPA-US-141 — Reserve and reconcile resource consumption

**Phase:** 0 · **Priority:** P0 · **Authority:** Proposed · **Owner:** Execution / Shared Infrastructure · **Implementation:** Not assessed (new criteria)

As an operator, I want atomic resource accounting so that concurrent work and failures cannot overspend shared budgets.

**Acceptance criteria**
1. Reserve all applicable caps atomically before dispatch using idempotent attempt keys, canonical locking and current grant/pool checks.
2. Reconcile actual provider usage and release unused capacity; stale result still charges usage; uncertain outcomes retain reservation for reconciliation.
3. Test concurrent caps, retries, duplicate receipts, period rollover, crash, revocation and price changes; no double-spend or false refund.

**Source trace / reuse:** TDEV-04 §6; US-007, 008

### PPA-US-142 — Persist and resume pending authorization requests

**Phase:** 4 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Authorization + Conversation · **Implementation:** Not assessed (new criteria)

As a persona user, I want a pending development approval to survive my absence and be requested when relevant.

**Acceptance criteria**
1. Persist correlated exact plan/task/scope/cost/alternatives/expiry and checkpoint; no unapproved operation is dispatched.
2. Authenticated explicit reply is idempotent and revalidated against current versions, selection, grant and budget; silence/expiry is not consent.
3. On approval new authorized operation/epoch gate is used; denial/revocation fences affected work and avoids repeat requests.

**Source trace / reuse:** TDEV-04 §6; US-014, 061, 068

### PPA-US-143 — Continue independent work while approval is pending

**Phase:** 4 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Goal / Task + Execution · **Implementation:** Not assessed (new criteria)

As a persona user, I want one blocked development branch not to stop all other authorized work.

**Acceptance criteria**
1. Re-evaluate authorized alternative without weakening requirements or bypassing explicit prohibition; otherwise block only affected work and dependents.
2. Independent eligible tasks continue within lifecycle, alignment, priority, grant and budget checks; no P2 work in Foreground/Inactive.
3. Resume affected work only after valid approval and fresh eligibility; test independent progress through denial/expiry/restart.

**Source trace / reuse:** TDEV-04 §6; US-051, 058, 142

### PPA-US-144 — Learn implementation and executor effectiveness from previous development outcomes

**Phase:** 6 · **Priority:** P1 · **Authority:** Proposed · **Owner:** Evaluation + Cognitive / Knowledge + Procedure · **Implementation:** Not assessed (new criteria)

As a persona user, I want engineering experience to improve future development choices without treating one success as universal truth.

**Acceptance criteria**
1. Record evidence-linked task class/complexity, executor/model revision, dependencies/environment, persistence and method, test outcomes, repair cause, actual cost/tokens/compute/time and separate user feedback from first development slice.
2. Compare comparable workloads and account for sample size, uncertainty, revisions, failure attribution and selection bias; retain negative/corrected evidence; privacy-safe scoped sharing only if approved.
3. Feed bounded recommendations into future solution/executor selection; held-out evaluation and rollback for accepted policy revisions; no automatic permission/budget/goal changes.

**Source trace / reuse:** TDEV-05 §8; US-082, 084, 088, 089, 096

## Adoption and integration

- Reconcile US-068 and these extensions; US-059/060/061/109/089 stay subject to DEC-05. US-096 remains its original model-routing proposal. No blanket adoption of companion proposals.
- If approved, add rows to canonical backlog, matrix and roadmap/crosswalk, and update consistency-test ID/count/decision inventories and proposed-only checklist as applicable in one reviewed change. Do not silently rewrite 124-story historical evidence or mark new criteria implemented.
- Deliver TDEV-A/B prerequisites before admitting any new P4-F3 effect. Independent review, exact-head CI and targeted integration evidence are required before promotion.
