# Phase 3.5 — Supplemental debugging and administration user stories

**Status:** F1–F6c merged; [F7 consolidated acceptance candidate and per-story residuals](p35-f7-consolidated-acceptance.md). Formal criteria remain open or blocked; no canonical promotion. **Baseline:** main `83b50105dc1d171a80f669479978ea1b17dafb7e` (9 December 2026). [Phase 3.5 plan](phase3-5-plan.md) · [Roadmap](development-roadmap.md).

18 supplemental stories PPA-US-145–162, deliberately after proposed TDEV 125–144. No canonical story is replaced, promoted, renumbered or moved; existing 124-row matrix and seven architectural phase exits remain intact. Priority P0 is within checkpoint, not original MVP. Authority: requested planning scope; detailed interface/engineering choices proposed for owner review. Existing confirmed architecture invariants remain binding. Do not infer formal architecture amendment, production deployment or TDEV/CRA approval. All stories require automated acceptance and explicit evidence before status changes. Existing partial foundations are reuse evidence, not completion of these criteria.

| Work package | Supplemental IDs |
|---|---|
| P3.5-F1 | 145, 146 |
| P3.5-F2 | 147, 148, 149, 150 |
| P3.5-F3 | 152, 153, 154 |
| P3.5-F4 | 155, 156 |
| P3.5-F5 | 157, 158, 160, 161 |
| P3.5-F6 | 151, 159 |
| P3.5-F7 | 162 |
| Total | 18 |

### PPA-US-145 — Authorize scoped diagnostic and administrative access

**Checkpoint:** P3.5-F1 · **Priority:** P0 · **Owner:** Shared Infrastructure / Authorization · **Authority:** Planned / proposed detail · **Implementation:** Bounded foundation closed; integrated criteria open

As a platform operator, I want separate user, observer, administrator and developer permissions so that inspection never becomes unrestricted access or execution authority.

**Acceptance criteria**
1. Server assigns authenticated actor, explicit user/instance scope, action permission and revocation state; deny unauthorized/cross-scope access for CLI and UI.
2. Private content inspection/export requires separate grant; metadata defaults, sensitive read/denial/mutation audit is bounded and redacted.
3. Inspect authorized inactive and selected instances without activation, presence update, persona computation or state mutation except diagnostic/audit access records.

**Source trace / reuse:** 001, 004, 006, 009, 015; application_auth.py (reuse, not equivalence).

### PPA-US-146 — Record structured and privacy-safe diagnostic events

**Checkpoint:** P3.5-F1 · **Priority:** P0 · **Owner:** Shared Infrastructure / domain owners · **Authority:** Planned / proposed detail · **Implementation:** Bounded foundation closed; integrated criteria open

As a developer, I want filterable diagnostic logs with causal identifiers and observed decisions, so that I can diagnose runtime failures without storing private data by default.

**Acceptance criteria**
1. Record timestamp, severity, domain, event/trace/turn/operation/profile refs as applicable, outcome and bounded reason; distinguish diagnostic logs, durable events, audit and cognitive records.
2. Support configurable levels ERROR/WARNING/INFO/DEBUG/TRACE and filtering; no secrets at any level, raw payload capture separate time-limited privilege, retention and deletion policy.
3. Bound queue/sink/output and show dropped records; failed logging does not silently mutate domain state or block conversation; no new model inference for diagnostics.

**Source trace / reuse:** 012, 015; observability.py; ARCH §12.

### PPA-US-147 — Trace a conversation turn or operation end to end

**Checkpoint:** P3.5-F2 · **Priority:** P0 · **Owner:** Conversation / Execution / Shared Infrastructure · **Authority:** Planned / proposed detail · **Implementation:** F2 closed for bounded continuation; integrated acceptance open

As a developer, I want a causal trace showing actual stages, context, model and tool decisions, owner commits and delivery, so that I can locate wrong decisions or latency.

**Acceptance criteria**
1. Trace by turn/response revision or operation, including related late cognition, proposal accept/reject/defer and event/outbox refs where instrumented.
2. Expose known inclusion/exclusion, routing and gating reasons, measured durations and usage references; unknown/not recorded stays unknown.
3. Read-only bounded query; no inference to invent explanation or fill every domain; redacted prompt inspection only with explicit privilege.

**Source trace / reuse:** 012, 010; get_turn_trace/get_conversation_metrics.

### PPA-US-148 — Inspect private cognitive and conversational state

**Checkpoint:** P3.5-F2 · **Priority:** P0 · **Owner:** Memory / Cognitive / Emotion / Relationship / Conversation · **Authority:** Planned / proposed detail · **Implementation:** F2 closed for bounded continuation; integrated acceptance open

As an authorized developer or observer, I want to inspect the agent's state and how it changes, so that I can validate continuity, emotion and learning.

**Acceptance criteria**
1. Inspect current/recent turns, dialogue topics/threads, summaries/watermarks, memory types/source lineage/currentness, retrieval candidates when recorded, reflections and intentions, predictions and relationship.
2. Distinguish baseline, persistent mood, immediate reaction, last recorded expressed affect and user estimate/confidence/expiry; no inference of hidden reasoning or verified user emotions.
3. Scoped paginated read views include revision/time and unknown state; no extra inference or mutation, respect correction/deletion policy.

**Source trace / reuse:** 001, 012; session_review.py and existing owners; ARCH §§19–20.

### PPA-US-149 — Inspect goal, procedure and runtime execution state

**Checkpoint:** P3.5-F2 · **Priority:** P0 · **Owner:** Goal / Task / Procedure / Execution / Runtime · **Authority:** Planned / proposed detail · **Implementation:** F2 closed for bounded continuation; integrated acceptance open

As a developer, I want to inspect the goal and task graph and operation lifecycle, so that I can diagnose stalled or rejected work.

**Acceptance criteria**
1. Show goal hierarchy/relationships, strategy selection/evidence, task dependencies and outcome qualification, procedure versions/run/step progress, currentness and known gate reasons.
2. Show selection/mode/epoch, preparation and ALIGN findings, priorities, queue/lease/claim/checkpoint/retry status, tool result/effect and notification status where present.
3. Inspection never claims or advances operations, completes tasks, changes presence or enables P2; inactive reads use explicit scope.

**Source trace / reuse:** 002, 003, 007, 046, 048, 052, 054; goal_state.py, operation_scheduler.py.

### PPA-US-150 — Provide a terminal-first developer CLI

**Checkpoint:** P3.5-F2 · **Priority:** P0 · **Owner:** Developer tooling / Shared Infrastructure · **Authority:** Planned / proposed detail · **Implementation:** F2 closed for bounded continuation; integrated acceptance open

As a developer, I want live logs, traces and state commands with text and JSON output, so that I can debug before a graphical UI is available.

**Acceptance criteria**
1. Install one CLI entry point with doctor, debug --follow/filter, trace turn/operation, inspect domains/models/budgets, bounded pagination and actionable exit statuses.
2. CLI queries existing shared inspection interfaces; no direct mutations or unrestricted SQL; explicit scope and identical redaction in JSON/text.
3. Keep terminal review and injection harnesses isolated; optional dry-run/replay uses separate disposable state/fakes and no real side effects; no accidental reset of persistent runtime.

**Source trace / reuse:** 011, 012; terminal-review-harnesses.md.

### PPA-US-151 — Launch and manage a persistent local application safely

**Checkpoint:** P3.5-F6 · **Priority:** P0 · **Owner:** Runtime Infrastructure / Persona Runtime · **Authority:** Planned / proposed detail · **Implementation:** F6a/F6b/F6c candidate: Linux private launcher, supervised existing workers, dependency checks, authenticated terminal chat, separate administration UI, explicit selection/departure/return and scoped successor credential handoff; live restart/health acceptance outstanding

As a local operator, I want reproducible startup, dependency health and controlled stop/restart, so that normal interaction and background work are not tied to a UI window.

**Acceptance criteria**
1. Launch/connect and report database, migrations, model provider, application and worker health; fail clearly without echoing credentials.
2. Opening/closing user/admin clients is distinct from explicit presence, selection and application stop; inspect/launch admin never activates persona.
3. Stop only owned processes with bounded graceful drain/checkpoint or explicit forced stop, preserve database and other workloads; restart restores state/config and does not repeat external effects.

**Source trace / reuse:** 002, 003, 007, 011; application_host.py, run_terminal_review.sh (isolated harness only).

### PPA-US-152 — Configure model providers and secure credentials

**Checkpoint:** P3.5-F3 · **Priority:** P0 · **Owner:** Model Gateway / Authorization · **Authority:** Planned / proposed detail · **Implementation:** F3a/b merged; F3c merged with both CI gates passing; fake-provider revocation regression; real cloud-live evidence BLOCKED

As an administrator, I want to register local Ollama and OpenAI API providers with secure credentials, so that provider integration does not require code edits.

**Acceptance criteria**
1. Version provider configuration, endpoint, enabled state, timeout and opaque credential reference; create/rotate/revoke through confidential authorized path, never return or log raw key.
2. Restrict endpoints and cloud destinations, prevent credential forwarding to unapproved origins; connection tests use bounded authorized synthetic data.
3. Retain Ollama adapter behavior; implement provider-neutral OpenAI API adapter for agreed text/structured capabilities with normalized failures; fake-provider and real smoke evidence distinguished.

**Source trace / reuse:** 009, 010; OllamaChatGateway; MODEL-REF-01 proposal.

### PPA-US-153 — Register model profiles with explicit permitted workloads

**Checkpoint:** P3.5-F3 · **Priority:** P0 · **Owner:** Model Gateway / Execution · **Authority:** Planned / proposed detail · **Implementation:** F3a/b merged; F3c merged with both CI gates passing; integrated owner/workload coverage

As an administrator, I want model capabilities, limits and allowed workloads configurable, so that an expensive cloud model can be restricted to tool creation.

**Acceptance criteria**
1. Create/list/update/enable/disable revisioned profiles referencing provider, model identifier, supported capabilities, context/output/concurrency limits and data policy.
2. Allow multiple profiles against one provider/key; explicit allowlist covers conversation, short/long summarization, cognition, memory, goal/procedure/research/tool selection/development/code review and embeddings as implemented; unsupported workloads deny.
3. A development-only OpenAI profile cannot receive conversation/summarization calls; local long-context summarizer can be distinct from primary conversation model; no development or tool authority from a profile.

**Source trace / reuse:** 010, 008; MODEL-REF-01/02 proposals; TDEV 129/136 proposed dependencies.

### PPA-US-154 — Route inference with versioned workload policies

**Checkpoint:** P3.5-F3 · **Priority:** P0 · **Owner:** Model Gateway / Execution · **Authority:** Planned / proposed detail · **Implementation:** F3a/b merged; F3c merged with both CI gates passing; strengthened source fences, lifecycle/cancellation/recovery and historical attribution

As an administrator, I want fixed, fallback, adaptive and disabled policies per workload, so that the best eligible model can be selected without hidden cloud use.

**Acceptance criteria**
1. Select only enabled profiles matching workload, capabilities, privacy and authority, with execution admission; fixed/fallback/disabled deterministic, adaptive restricted to measured eligible profiles or deterministic preference.
2. Persona override may narrow global policy only; no silent cloud fallback, no extra mandatory inference, unavailable model fails/defer safely.
3. Record requested workload, policy/profile revisions and selection reasons; queued/running work rechecks revocation and privacy before dispatch; configuration survives restart and changes do not silently rewrite past attribution.

**Source trace / reuse:** 008, 009, 010, 012; MODEL-REF-02 proposal.

### PPA-US-155 — Account for inference usage and context allocation

**Checkpoint:** P3.5-F4 · **Priority:** P0 · **Owner:** Model Gateway / Shared Infrastructure · **Authority:** Planned / proposed detail · **Implementation:** F4d candidate: normalized provider usage, dispatch-specific host character allocation and scoped diagnostics; exact category tokens, rates and formal acceptance outstanding

As an administrator and developer, I want to inspect token usage and context composition by workload and model, so that I can measure costs and improve response performance.

**Acceptance criteria**
1. Normalize provider input/output and optional cache/reasoning token counts as available; distinguish actual/estimated/unknown, rate currency/version, latency and request/profile/operation correlation.
2. Show per-turn context category allocation and limits, model/workload/instance totals, retries/failure usage; avoid double count on duplicate completion.
3. No fabricated first-token latency or GPU/price metrics; usage metadata excludes raw prompts, credentials and provider reasoning content.

**Source trace / reuse:** 008, 012; ModelReply lacks usage; observability.py.

### PPA-US-156 — Configure and enforce model and operation budgets

**Checkpoint:** P3.5-F4 · **Priority:** P0 · **Owner:** Execution / Authorization · **Authority:** Planned / proposed detail · **Implementation:** F4d candidate: registered live admission, configurable P0 headroom and scoped budget inspection; broader quotas and formal integrated acceptance outstanding

As an administrator, I want resource and token limits applied before dispatch, so that optional cognition and expensive tools cannot exhaust interactive capacity.

**Acceptance criteria**
1. Configure scoped global/provider/model/workload/instance/operation hard/soft limits, windows and reservations; most restrictive applicable hard cap governs.
2. Reserve/reconcile/release atomically via existing Execution admission, including retry/crash/unknown usage; reject/defer over budget, preserve P0 capacity and existing P2 authority.
3. Inspect configured vs measured/estimated use, quota alerts and denial reasons; concurrency tests prevent double charge/unsafe oversubscription; no new scheduler.

**Source trace / reuse:** 007, 008, 009, 012; configure_resource_pool.

### PPA-US-157 — Create and manage goals through an authorized administrative workflow

**Checkpoint:** P3.5-F5 · **Priority:** P0 · **Owner:** Goal / Task / Authorization · **Authority:** Planned / proposed detail · **Implementation:** F5b2 candidate: direct creation/status/arbitration, exact approval, source-aware delegated producers and session review, scoped readback and preview maintenance; integrated acceptance pending

As an authorized user or administrator, I want to enter goals directly and review priorities and outcomes, so that I can manage the persona without awkward conversational commands.

**Acceptance criteria**
1. Present explicit objective, success criterion, scope, horizon/window, parent/priority and action preview; owner validates constraints and authorization.
2. Use a reviewed typed administrative approval source with actor, evidence, exact approved action, expected version, receipt and audit; no fabricated conversational turn or platform role automatically authorizing a user objective. If approval incomplete, inert proposal and existing approval route.
3. Create/approve goal, change permitted priority/status, inspect evidence and read back committed or pending result; stale/replay/unauthorized changes safe, strategies/tool permissions not implicitly authorized.

**Source trace / reuse:** 006, 009, 046, 048, 051, 058; goal_state.py existing exact user confirmation.

### PPA-US-158 — Manage persona and runtime configuration through typed owner commands

**Checkpoint:** P3.5-F5 · **Priority:** P0 · **Owner:** Persona Runtime / domain owners / Authorization · **Authority:** Planned / proposed detail · **Implementation:** F5a/F5c candidate: model/budget configuration, scoped cancellation, bounded safe suspended readmission and versioned capability restriction; individual grant controls and remaining persona configuration outstanding

As an administrator, I want controlled configuration and operational actions, so that the running application can be managed without database editing.

**Acceptance criteria**
1. View/edit allowed persona configuration, model routing, budgets, tool enablement and authorized permissions through versioned owner contracts; stable identity/role changes require explicit approved configuration.
2. Cancel or safely retry eligible task/operation through owner; unknown external effects require reconciliation, never force READY or bypass epoch/generation fence.
3. Audit actor, action, scope, receipt and outcome; conflict/revocation/idempotency enforced. Inspection and administrative login cannot change presence; explicit lifecycle actions separate.

**Source trace / reuse:** 002, 006, 007, 009, 104; operation_control.py, lifecycle.py.

### PPA-US-159 — Provide a functional separate local administration UI

**Checkpoint:** P3.5-F6 · **Priority:** P0 · **Owner:** Application / Administration · **Authority:** Planned / proposed detail · **Implementation:** F6b/F6c candidate: separate native administration client, fixed metadata/private views, user/owner approvals, model/budget editor, optional trusted credential issuance and exact selected-persona lifecycle controls; exact-head CI and live acceptance outstanding

As an administrator, I want a simple local UI for configuration, state and usage, so that I can manage the agent without using developer commands for routine work.

**Acceptance criteria**
1. Pages expose overview, conversation/trace, cognitive/memory/affect/relationship, goals/strategies/tasks/procedures, tools/operations, models/routing, budgets/audit using shared API.
2. Authorized configuration and goal workflows display validation, exact action confirmation, stale conflict and accepted/pending outcome; no raw credential retrieval; private access explicit.
3. Normal user chat stays separate, app/worker continue when admin UI closes, loopback/trusted transport only by default; no remote deployment claim or visual polish dependency.

**Source trace / reuse:** 001, 006, 010, 012; application_host.py.

### PPA-US-160 — Review and correct private state without bypassing evidence

**Checkpoint:** P3.5-F5 · **Priority:** P0 · **Owner:** Memory / Cognitive / Emotion / Privacy · **Authority:** Planned / proposed detail · **Implementation:** F5d candidate: consented owner-qualified review, genuine-turn correction, retraction, reflection rejection, affect dismissal and pending memory erasure; actual retention processing/propagation acceptance outstanding

As an authorized user or administrator, I want to review and request correction of memory, reflections and affect, so that inaccurate internal state can be resolved transparently.

**Acceptance criteria**
1. Show source, confidence status, revision and currentness; distinguish user fact, hypothesis, self-report, affect estimate and persona expression.
2. Correction/invalidation/deletion request routes through appropriate owner with explicit authority, provenance and version; no arbitrary thought-as-fact or unreviewed persistent emotion editing.
3. Respect retention/withdrawal and derived diagnostic access; report pending/incomplete propagation rather than claim erasure; no raw prompt or private dump published to public repo.

**Source trace / reuse:** 001, 006, 015; ARCH §§19–20; CRA-13 proposed.

### PPA-US-161 — Inspect and control operational health and capabilities

**Checkpoint:** P3.5-F5 · **Priority:** P0 · **Owner:** Execution / Runtime / Tool Gateway · **Authority:** Planned / proposed detail · **Implementation:** F5c candidate: scoped health, cancellation, bounded safe re-admission and registered capability policy gates; integrated acceptance and wider operator controls outstanding

As an operator, I want to review registered tools, worker status and operation outcomes and exercise safe controls, so that background failures can be diagnosed and contained.

**Acceptance criteria**
1. Inspect registry capabilities/permissions, operation correlation, current leases/epochs, preparation/alignment, checkpoints, retry/unknown effects, resource pools and errors with scoped metadata.
2. Authorized cancellation, disable/revoke, or safe retry follows existing owner commands and immediately affects eligibility/dispatch per contract; no forced execution of inactive work.
3. Recover from crash and restart without duplicate effects; admin monitoring cannot block P0 or create new P2 admission; capability registration/use remain separate authorization.

**Source trace / reuse:** 002, 003, 007, 008, 009, 012; existing Phase 4 contracts.

### PPA-US-162 — Demonstrate integrated Phase 3.5 acceptance

**Checkpoint:** P3.5-F7 · **Priority:** P0 · **Owner:** Evaluation / Shared Infrastructure / all owners · **Authority:** Planned / proposed detail · **Implementation:** F7 candidate: verified F6c baseline, isolated real launcher/worker/restart/registered inference acceptance and paired observations; exact-head CI, target-host protocol/evidence, cloud decision and residual acceptance outstanding

As an operator, I want reproducible evidence that diagnostics and administration are safe and usable before expanding autonomy, so that regressions are visible.

**Acceptance criteria**
1. Run consolidated E1–E7 gate, existing Phase 0/1 and affected Phase 2–4 tests on exact candidate; include isolated negative authorization, stale/retry, secret redaction, selection, restart and contention cases.
2. Exercise real local model and persistent application; record normalized usage and measured target-host overhead with agreed thresholds. Cloud smoke with authorized credential separately, otherwise explicitly blocked/local-only scope decision.
3. Publish nonprivate traceability and per-criterion PASS/FAIL/BLOCKED/NOT RUN with exact evidence; no original formal phase exit waived, no new TDEV authority, no private artifacts in Git.

**Source trace / reuse:** 011, 012, 008; ARCH §14; Phase 3.5 exit criteria.

## P3.5-F1 closure evidence (9 December 2026)

[First bounded F1 slice](p35-f1-inspection-observability.md) merged #250, exact tested head Phase 0/1 CI PASS. [F1b](p35-f1b-consent-collection.md) merged #251, exact tested head Phase 0/1 CI PASS. [Bounded F1 closure](p35-f1-closure.md) owner-approved; US-145/146 foundation implemented and tested, integrated criteria remain open where dependent on subsequent increments; no canonical or formal exit promotion. Actual private payload access/capture/export, administrative mutation, host integration and broader owner instrumentation remain gated by respective owner-path work.

## P3.5-F2a merged evidence (9 December 2026)

[F2a implementation](p35-f2a-developer-cli.md), merged #252 with both CI workflows passing on the exact tested head, implements a bounded metadata-first developer CLI, guarded read models, durable causal trace, measured conversation stages and opt-in live diagnostic collection. US-147–150 remain open for executable evidence and remaining owner-specific private projections, detailed workflow/currentness and broader producer instrumentation. Model/budget registry views remain explicitly unavailable until F3/F4. No canonical or formal exit promotion.

## Evidence and status maintenance

For each criterion retain test reference, tested commit, actual result, integration/provider/hardware evidence where applicable, unresolved limitations and owner acceptance. Keep private artifacts outside Git. Existing canonical implementation classifications remain unchanged until separately reconciled. The integrated [exit criteria E1–E7](phase3-5-plan.md#exit-criteria) govern the checkpoint, not the initial Phase 0–1 MVP. No new story status is promoted by this planning document.

## P3.5-F2b candidate evidence (9 December 2026)

[F2b implementation](p35-f2b-private-diagnostics.md) extends US-147–150 through fixed private owner projections, separately authorized export, read-time evidence/consent fencing, qualified task/procedure findings and recorded goal/ALIGN/retrieval evidence. Summary and cognition runners emit actual gateway/owner/operation stages; the affect view distinguishes recorded intended reaction from persistent mood and observed expression. New executable tests are pending CI; full effective goal achievement, exhaustive retrieval/context decision accounting, other worker coverage and formal F2 acceptance remain open. No canonical story or exit promotion.

### F2c continuation and closure evidence

[F2c implementation](p35-f2c-processing-diagnostics.md) and [bounded F2 closure ledger](p35-f2-closure.md) record the coverage, limitations and acceptance condition for US-147–150. No canonical story or formal Phase 3.5 exit is promoted by this continuation.

### F3a continuation

[F3a model registry and routing foundation](p35-f3a-model-registry.md) records bounded implementation and remaining runtime integration for US-152–154. No formal exit or TDEV authority is promoted.

### F3b continuation evidence

[F3b runtime routing](p35-f3b-runtime-routing.md) binds existing owners to registered profiles, with explicit opt-in and fail-closed routing. US-152–154 remain open for reviewed executable evidence and F3c closure; no formal E4/E7 promotion.

### F3c continuation and closure evidence

[F3c integrated validation and bounded closure ledger](p35-f3c-validation-closure.md) records the current call-site inventory, targeted registered-path regressions, local and fake-provider evidence, outstanding real cloud-live check and explicit closure conditions. No canonical story, formal E4/E7 acceptance or TDEV authority is promoted.

### F4a continuation

[F4a normalized inference usage and persistent accounting](p35-f4a-inference-accounting.md) records the verified #257 merge and bounded US-155 candidate. Exact-head tests, cost/rate and detailed context accounting, US-156 budgets, and formal E4/E7 remain open.

### F4b continuation

[F4b configurable budgets and resource reservations](p35-f4b-budget-reservations.md) records the merged F4a dependency, bounded Execution policy replacement and transaction-level reservation candidate for US-156. No live enforcement or formal E5 closure; F4c integration and F4d diagnostics/acceptance remain open.

### F4c continuation

[F4c priority-aware registered admission](p35-f4c-budget-enforcement.md) records bounded US-156 implementation; formal E5 remains open for F4d validation.

### F4d continuation

[F4d context accounting and budget diagnostics](p35-f4d-accounting-diagnostics.md) records bounded US-155/156 coverage and remaining formal E5 blockers. No canonical story promotion or Phase 3.5 exit declaration.

### F5a continuation

[F5a administrative configuration boundary](p35-f5a-administrative-configuration.md) records the first bounded US-158/161 candidate and F5b–d sequencing. US-157/160 and formal F5 acceptance remain open.

### F5b continuation

[F5b authenticated user goal administration](p35-f5b-authenticated-goal-administration.md) records bounded US-157 coverage, direct approval provenance, and follow-up priority/legacy compatibility gaps.

### F5b2 continuation

[F5b2 Goal arbitration and provenance integration](p35-f5b2-goal-arbitration-provenance.md) records the remaining US-157 implementation candidate and limitations before F5c. No formal F5 closure.

### F5c1 continuation

[F5c1 operational cancellation and scoped health](p35-f5c1-operational-cancellation.md) records bounded US-158/161 coverage and remaining F5c2 work.

### F5c2 continuation

[F5c2 safe retry and capability policy](p35-f5c2-safe-retry-capability-policy.md) records bounded US-158/161 implementation and residuals.

### F5d continuation / bounded closure candidate

[F5d private-state administration and closure ledger](p35-f5d-private-state-administration.md) records US-157/158/160/161 coverage and remaining gates. No formal F5 acceptance or canonical backlog promotion; F6/F7 must preserve residuals.

### F6a continuation

[F6a persistent local runtime and conversation client](p35-f6a-local-runtime-launcher.md) records bounded US-151 coverage. F6b administration UI remains open; F5/F7 residuals retained.

### F6b continuation / bounded client candidate

[F6b functional local administration UI](p35-f6b-local-administration-ui.md) records US-151/159 coverage and the distinct authenticated selection/receipt gap. No formal F6 acceptance; F5 and F7 residuals remain.

### F6c continuation / bounded F6 closure candidate

[F6c authenticated persona selection and lifecycle integration](p35-f6c-authenticated-lifecycle.md) addresses the distinct selected-persona control gap. F6a/b/c remain implementation candidates pending exact-head review and F7 consolidated deployment/worker/provider acceptance. No formal promotion.

### F7 candidate evidence

[F7 consolidated acceptance and residual ledger](p35-f7-consolidated-acceptance.md) verifies merged F6c CI evidence and adds isolated live deployment and per-gate evidence collection. No formal phase or canonical promotion; E1–E7 remain controlling.

### F7a target-host continuation

PR #271 passed both CI gates and its actual deployment artifact was inspected. [F7a target-host validation](p35-f7a-target-host-validation.md) provides the operator protocol and threshold runner for US-151/156/159/162. Bounded CI evidence is verified; actual target run, manual deployment, full E5 scope and independent cloud/administrative residuals remain open. No formal promotion.

### F7b provider continuation

[F7b verification and local-only scope](p35-f7b-provider-verification.md) addresses US-152/153/154/162 evidence preparation. Existing fake OpenAI and live local evidence are not live cloud verification. Operator decision or real authorized probe remains outstanding; no formal promotion.

### F7c administrative closure continuation

[F7c administrative residuals and formal closure ledger](p35-f7c-administrative-closure.md) records US-157–162 bounded owner paths and residuals. F7c1 adds selected-persona label configuration, Procedure grant withdrawal and trusted quarantine reconciliation; US-104 stable role configuration, other grants, retention and remaining operator evidence stay open. No canonical promotion.

### Consolidated closure review (16 December 2026)

See the [post-ADM-7 consolidated review](phase3-5-consolidated-closure-review.md) for verified merged CI, inspected artifact evidence, the updated E1–E7 and US-145–162 reconciliation, and finite remaining closure actions. Automated integrated acceptance passed; formal exit remains OPEN/BLOCKED. No original criterion or independent prior-phase gate is waived.
