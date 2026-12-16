# ADM-7 — Integrated acceptance and closure gate

**Status: OPEN / BLOCKED for final acceptance.** ADM-7 adds executable
integration gates and reconciles the available package evidence. It does
not certify all 58 requirements, change the Phase 3.5 exit criteria, or
authorize a new production capability.

## 1. Verified merged baseline

Main: `f6bb1c1595f3584976eec320ded69c5dea459cae`, merged PR #319,
reviewed candidate head `ee731ed543597577d87eb3595425cce9d22785e1`.
All four exact-head workflows completed successfully on 16 Dec 2026:

| Workflow | Run | Verified result |
|---|---|---|
| Phase 0 contracts | [49753189283](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49753189283) | 2,500 + 2,156 passed; 9 + 8 skipped; aggregate passed |
| Phase 0 driver-free evidence | Same run, acceptance-evidence | 1,928 passed, 696 skipped; native GUI and evidence steps passed |
| ADM dashboard build and contracts | [49753189268](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49753189268) | Success |
| Phase 1 live integrated acceptance | [49753189273](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49753189273) | Success |
| MVP-03C.1 target-model observational benchmark | [49753190105](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49753190105) | Success; not human-quality acceptance |

Optional suitability-profile job skipped, not a required gate. Counts
are from the prior job logs, not the new ADM-7 candidate. The earlier
comparison fixture and shared-queue isolation corrections passed CI.
No claim that shared-queue interference was independently reproduced.

## 2. Requirement ledger (58 unique IDs, 54 source-mapped)

Source basis: merged package documents
[p35-adm-1a-admin-http](p35-adm-1a-admin-http.md),
[1B](p35-adm-1b-dashboard.md), [1C](p35-adm-1c-launcher.md),
[1D](p35-adm-1d-worker-control.md), [2A](p35-adm-2a-protected-credentials.md),
[2B](p35-adm-2b-model-configuration.md), [2C](p35-adm-2c-resource-budgets.md),
[3A](p35-adm-3a-turn-diagnostics.md), [3B](p35-adm-3b-context-diagnostics.md),
[4A](p35-adm-4a-execution-diagnostics.md), [4B](p35-adm-4b-autonomy-recovery-controls.md),
[5A](p35-adm-5a-persona-state.md), [5B](p35-adm-5b-memory-workflow.md),
[6A](p35-adm-6a-diagnostic-controls.md), [6B](p35-adm-6b-behavioral-testing.md).

The original P35_ADM_Development_Plan_v1 requirement matrix was not found
in the checked-out repository or available project sources. Package
summaries support 54 IDs with documented implementations and limitations;
they are not a substitute for the original acceptance wording. The four
DBG-G3–G6 IDs are deliberately not assigned invented requirement text.
ADM-0's source inventory and approved decisions must be rechecked against
the original plan when supplied. Rows below are a traceability inventory,
not 58 PASS declarations. References to test files are existing coverage
locations, not individually certified full requirement coverage. ADM-7
tests are new candidate gates pending execution.

| ID | Package | Documented capability / gap | Evidence location / residual |
|---|---|---|---|
| ADM-A1 | 1A | Typed scoped API and owner preview/approval/receipt | test_admin_http.py; test_admin_http_integration.py |
| ADM-A2 | 1B | React shell, authority login and real pages | dashboard build; ADM-7 Chromium navigation |
| ADM-A3 | 1A/1B | HTTP and WebSocket authentication, scope and revocation | test_admin_http.py; test_admin_stream.py; ADM-7 Chromium |
| ADM-A4 | 1B | Bounded live feed, cursors, backpressure and reconnect | test_admin_stream.py; stream.test.ts; ADM-7 Chromium |
| ADM-A5 | 1C | Independent launcher/attach; browser exit does not stop runtime | test_admin_web_launcher.py; test_p35_f7_live_deployment.py; ADM-7 Chromium |
| ADM-B1 | 1C | Confirmed supervisor start/stop/restart | test_admin_runtime.py; test_p35_f7_live_deployment.py |
| ADM-B2 | 1C | Same-UID owner lock, duplicate/start/stale protection | test_admin_runtime.py; test_admin_web_launcher.py; ADM-7 live |
| ADM-B3 | 1C | Observed deployment/application/worker liveness | test_admin_runtime.py; ADM-7 Chromium |
| ADM-B4 | 1C | Dependency and restore readiness; no inferred inference success | test_admin_runtime.py |
| ADM-B5 | 1C | Authenticated lifecycle list, switch/depart/return, receipt and successor | test_admin_runtime_http.py; ADM-7 Chromium depart/return |
| ADM-B6 | 1D | Registered worker settings and safe role control | test_admin_worker_control.py; test_admin_worker_http.py |
| ADM-C1 | 2A | Protected credential backend and scoped availability | test_credential_backend.py; test_admin_credentials.py; real desktop pending |
| ADM-C2 | 2A | Add/rotate/revoke with revision and receipt fences | test_admin_credentials.py; real desktop pending |
| ADM-C3 | 2B | Provider edit and dependency-safe removal | test_admin_models.py |
| ADM-C4 | 2B | Model profile edit, capabilities, limits and retained history | test_admin_model_contracts.py; test_admin_models.py |
| ADM-C5 | 2B | Workload and persona route eligibility | test_admin_models.py; test_p35_f3c_integration.py |
| ADM-C6 | 2B | Fixed/fallback/adaptive declared ordering | test_admin_models.py; test_p35_f3a_model_contracts.py |
| ADM-C7 | 2B | Explicit revision-pinned synthetic model probes | test_admin_models.py; target provider verification pending |
| ADM-C8 | 2C | Budget rules, P0 reservations, scope and actual admission | test_admin_budgets.py; test_p35_f4c_budget_enforcement.py |
| ADM-C9 | 2C | Reported versus reserved usage and measured duration | test_admin_budgets.py; test_p35_f4d_integrated_accounting.py; cost source absent |
| DBG-D1 | 3A | Bounded turn list and recorded timeline | test_admin_turns.py |
| DBG-D2 | 3A | Actual rule preflight and tentative intent metadata | test_admin_turns.py |
| DBG-D3 | 3A | Observed subsystem/gate decisions; missing evidence explicit | test_admin_turns.py |
| DBG-D4 | 3A | Actual gateway branch and skip; general depth policy unavailable | test_admin_turns.py; PARTIAL |
| DBG-D5 | 3A | Inline/deferred/async handling; passive policy unavailable | test_admin_turns.py; PARTIAL |
| DBG-D6 | 3A | Observed reply wait and linked operations; general dependency ledger absent | test_admin_turns.py; PARTIAL |
| DBG-D7 | 3B | Recorded context composition and budget observations | test_admin_context.py |
| DBG-D8 | 3B | Recorded retrieval gates/ranks and consent-gated source read | test_admin_context.py; test_admin_context_contracts.py |
| DBG-D9 | 3B | Actual route/admission/fallback and outcome | test_admin_context.py; test_p35_f4d_integrated_accounting.py |
| DBG-D10 | 3B | Exact response-linked async evidence; range association distinct | test_admin_context.py; PARTIAL where telemetry absent |
| DBG-D11 | 3A | Measured turn stages; first-token timing not measured | test_admin_turns.py; PARTIAL |
| DBG-E1 | 5A | Current/stored mood and categorical reactions; older numeric history absent | test_admin_persona_state.py; PARTIAL |
| DBG-E2 | 5A | Tentative affect estimate, uncalibrated confidence and source lineage | test_admin_persona_state.py |
| DBG-E3 | 5A | Relationship count, familiarity, rapport and preference lineage | test_admin_persona_state.py; historical numeric gaps |
| DBG-E4 | 5A | Stored reflection and consent-gated eligible content | test_admin_persona_state.py |
| DBG-E5 | 5B | Memory categories, paging, eligibility and explicit private projection | test_admin_memory_workflow.py; ADM-7 Chromium consent withdrawal |
| DBG-E6 | 5B | Stored summaries and separate cognitive/summary watermarks | test_admin_memory_workflow.py; test_phase2_summaries.py |
| DBG-E7 | 5B | Dialogue threads, pending acts and resolution | test_admin_memory_workflow.py; test_phase1_dialogue.py |
| DBG-E8 | 5B | Exact goal ancestry, assessments and alignment evidence | test_admin_memory_workflow.py; memory_workflow.test.ts |
| DBG-E9 | 5B | Strategy selection, pinned procedures and run/step evidence | test_admin_memory_workflow.py; test_phase3_runs.py |
| DBG-E10 | 5A | Recorded history and predecessor/revision, no reconstruction | test_admin_persona_state.py; PARTIAL where history absent |
| DBG-F1 | 4A | Operation/task lists and retained state | test_admin_execution.py |
| DBG-F2 | 4A | Priority and resource reservation accounting | test_admin_execution.py; physical utilization not measured |
| DBG-F3 | 4A | Observed selection/presence/generation/epoch | test_admin_execution.py; ADM-7 Chromium lifecycle |
| DBG-F4 | 4A | Preparation, alignment, readiness and checkpoints | test_admin_execution.py; test_phase4_preparation.py |
| DBG-F5 | 4B | Observed autonomous task admission and selection reasons | test_admin_execution_controls.py; test_phase4_autonomy.py |
| DBG-F6 | 4A | Exact dependencies, claim/outbox events and retained timings | test_admin_execution.py |
| DBG-F7 | 4B | Cancel/suspend/recovery/checkpoint evidence and unknown outcomes | test_admin_execution_controls.py; test_phase0_operations.py |
| DBG-F8 | 4A | Scoped model budget windows, denial and dispatch duration | test_admin_execution.py; test_p35_f4d_integrated_accounting.py |
| DBG-F9 | 4B | Exact application cancellation/resume controls and receipts | test_admin_execution_controls.py; ADM-7 Chromium application authority |
| DBG-G1 | 6A | Actual application threshold and audit; worker adjustment unsupported | test_admin_diagnostic_levels.py; ADM-7 Chromium; PARTIAL |
| DBG-G2 | 6A | Filtered bounded collected metadata tail | test_admin_diagnostic_logs.py |
| DBG-G3 | 6B | Original requirement wording not recovered | UNRECONCILED |
| DBG-G4 | 6B | Original requirement wording not recovered | UNRECONCILED |
| DBG-G5 | 6B | Original requirement wording not recovered | UNRECONCILED |
| DBG-G6 | 6B | Original requirement wording not recovered | UNRECONCILED |
| DBG-G7 | 6A | Explicit audited metadata-only export | test_admin_diagnostic_logs.py; diagnostic_tools.test.ts |
| DBG-G8 | 6A | Bounded failure/unknown operation and dispatch overview | test_admin_diagnostic_logs.py |

Totals: A 5, B 6, C 9, D 11, E 10, F 9, G 8 = 58. All 58 IDs accounted
for; 54 mapped to merged package documentation; four unreconciled.
A PARTIAL or unavailable observation does not become an acceptance waiver
merely because the UI labels the gap accurately. Original-plan comparison
and owner disposition are still required for every residual.

ADM-6B specifically: merged code supports fixed single-model and comparison
runs, cooperative cancellation, private artifacts and initial review-packet
status. Interactive review is terminal-backed; browser chat and completed
human-review/adjudication refresh remain unimplemented. Current run handles
are process-lifetime; inherited ownership lock survives dashboard shutdown.
The four exact G requirements remain unknown; do not silently assign these
capabilities to specific G3–G6 IDs.

## 3. New automated acceptance gates

### ADM-7 Browser

`tests/adm_browser_acceptance.py` is an explicit pytest entry point. The
existing ADM workflow builds the actual production React assets and uses
pinned acceptance-only Playwright Chromium against a real loopback Uvicorn
server, real PostgreSQL and same-UID supervisor Unix sockets. It uses
synthetic users, an in-memory credential backend, a fake worker child and
deterministic gateway; no external secret store, real provider or actual
native supervisor child process is claimed. Existing launcher and F7 live
tests cover separate portions of that behavior.

The browser test checks:
- Five distinct authority sessions, opaque HttpOnly Strict cookie, no
  local/session-storage credential, logout, denied cross-authority requests
  and foreign instance access.
- Actual diagnostic threshold preview/confirm/readback, no mutation on
  preview, and blocked evaluation while the existing supervisor holds its
  owner lock.
- Real configuration registry, credential and budget owner reads.
- Real lifecycle departure/return preview, approval and persisted owner
  state, not an inferred browser status; separate application controls.
- All inspection page entry points, scoped real WebSocket delivery,
  foreign diagnostic exclusion, owner session revocation and UI clearing.
- Explicit consent-gated private memory display, then real grant withdrawal
  and browser clearing without extra inference.
- Browser and adapter shutdown leave the supervisor and foreground
  selection unchanged. No uncaught browser JavaScript error.

The explicit database fixture requires an opt-in, empty named loopback
`adm_browser_ci` database and no ambient libpq overrides; it does not
reuse or drop an existing persona database. The test does not run in the
default Phase 0 collection, preserving prior sharding/coverage contracts.
The workflow is the required explicit invocation; a missing browser or
database is a failed job, not a skip.

### ADM-7 Live evaluation

`tests/adm_live_evaluation_acceptance.py` is another explicit CI entry
point. The separate ADM workflow job starts a dedicated Ollama container,
installs two small distinct model tags (qwen2.5:0.5b and qwen2.5:1.5b),
and uses the actual authenticated HTTP adapter and evaluation controller,
child runner, existing disposable Compose PostgreSQL template and real
model calls. It requires verified evidence for both models on the same
short preference-recall scenario in model-only mode; the existing
full/model-only/both deterministic regression remains unchanged.
It checks case count, contract and behavioral-check results, timed
deliveries, evidence validation and independent-review pending state.
It also checks the inherited runtime lock, duplicate request replay,
new-run rejection, blocked runtime startup and exact cooperative
cancellation of a separate single-model run, terminal outcome and owned
container/network/volume cleanup. Cancellation may be observed before the
first model call; this is not proof of interrupting an active model call.
An uncertain publication/cleanup remains a failure; the test does not
force-remove retained evaluation projects. No arbitrary shell, DB or
provider supplied from the browser.

The dedicated host job uses the established local Docker and Ollama path.
Two small CPU CI models are a technical execution check, not target-model
quality, SLA or target-host physical isolation evidence. Model tags alone
are not immutable hardware/provenance attestation. Only a fixed
content-free result summary is uploaded on success; no raw bundles,
prompts, model map, scorecards, runner logs or user content.
Browser evidence is a success-only JUnit file, no screenshot/trace or
credential artifact. Existing CI gates, dependencies and migrations are
unchanged except for the additive acceptance-only browser installation
and ADM workflow steps/jobs. No new runtime dependency or scheduler.

### First ADM-7 CI correction (PR #320)

[Initial ADM workflow 49764885859](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49764885859): the live evaluation job passed; the browser job failed during Playwright installation, before browser execution. The hosted `ubuntu-latest` image resolved to Ubuntu 26.04, unsupported by Playwright 1.56.0. Pin only the browser/build job to `ubuntu-24.04`, preserving the pinned Playwright dependency, actual Chromium installation, all acceptance assertions and the separate live-model job. Static review also identified that the execution-diagnostics initial tab issues `POST /execution/queue`; verify that request, then explicitly open Lifecycle & alignment and verify `GET /execution/overview`. [Phase 0 run 49764885777](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49764885777) succeeded. The corrected browser gate still requires exact-head CI evidence; no browser test pass is claimed.

## 4. Target-host manual acceptance (not executed)

Perform on the actual intended Linux desktop with a separate synthetic
deployment, the existing owner/issuer and explicitly approved local
configuration. Use the existing [launcher instructions](p35-adm-1c-launcher.md),
[protected credential instructions](p35-adm-2a-protected-credentials.md),
[offline testing instructions](p35-adm-6b-behavioral-testing.md) and
[F7a protocol](p35-f7a-target-host-validation.md). Do not use real private
conversation data, production databases or tokens in a report. Record
reviewed checkout SHA, exact model tags/digests, OS/desktop, hardware,
configuration scope, test date, observation, PASS/FAIL/BLOCKED and a safe
evidence reference for each check; do not copy private logs into Git.

| Gate | Actual host check | Current disposition |
|---|---|---|
| M01 | Build/install, launch/attach actual runtime, start/restart/stop, workers, dependency checks, close/reopen without stopping | NOT RUN |
| M02 | Authenticated selection switch/successor, departure/return, application exact approval and receipt, scope isolation | NOT RUN |
| M03 | Actual Secret Service unlocked/locked/unavailable and add/rotate/revoke on KDE/X11 and COSMIC/Wayland as applicable; no secret display or storage in browser | NOT RUN; headless backend deferred |
| M04 | Local/cloud provider policy, model/profile edits, explicit probes and real budget admission/usage; no unapproved billable call | NOT RUN; separate provider evidence needed |
| M05 | Real turn/context/async diagnostics, private consent grant/withdrawal, memory/goal/procedure state, log filter/export and failures | NOT RUN |
| M06 | Actual registered background work, P0 headroom and resource accounting; no invented physical metrics | NOT RUN; F7a performance protocol separate |
| M07 | Real offline single and two-model comparison in intended configuration, full/model-only/both where supported; record runtime lock and evidence/cleanup | NOT RUN |
| M08 | Interactive terminal human and goal-injection review, real session/restart/step continuity; two independent blinded reviewers and adjudication | NOT RUN; browser chat and review refresh absent |
| M09 | Cancel during a real active scenario step; no forced kill, false completion or unrelated Docker/runtime mutation; recovery after dashboard restart | NOT RUN |
| M10 | Keyboard navigation, normal viewport, disconnect/expiry/reload/late responses; private display clearing and actual target desktop browser | NOT RUN |

Manual operator confirmation and independent human review are separate
from automated technical tests. No automatic winner or natural-language
quality acceptance. No owner-approved threshold or waiver has been
created here. Keep prior F7, privacy, retention and provider gates open
where their evidence is still missing.

## 5. Exit disposition

ADM-7 is **implementation of the acceptance gate**, not an acceptance
promotion. Require:
1. exact-head full Phase 0 regression and both ADM workflow jobs successful;
   preserve independent Phase 1/F7 and target-model evidence where applicable;
2. reconcile the original 58-row plan, exact requirement wording, known
   telemetry gaps and DBG-G3–G6 before assigning final row verdicts;
3. complete the actual target-host and human-review checklist or obtain an
   explicit owner disposition on each unsupported/partial item;
4. record evidence and decisions in this ledger before closing ADM-7.

Current authoring limitations: repository access through GitHub connector;
no actual target host, local Docker/PostgreSQL/Ollama, Chromium, full
checkout or Python integration execution verified in this environment.
Candidate workflows must run and be reviewed. No formal 58/58 acceptance,
no full Phase 3.5 closure, no Phase 4 promotion, and no merge performed.
Rollback: revert the new explicit tests, ADM workflow additions and this
ledger; no production state or schema migration to reverse.

### Consolidated closure review (16 December 2026)

See the [post-ADM-7 consolidated review](phase3-5-consolidated-closure-review.md) for verified merged CI, inspected artifact evidence, the updated E1–E7 and US-145–162 reconciliation, and finite remaining closure actions. Automated integrated acceptance passed; formal exit remains OPEN/BLOCKED. No original criterion or independent prior-phase gate is waived.
