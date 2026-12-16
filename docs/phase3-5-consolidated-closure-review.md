# Phase 3.5 — Consolidated closure review (F7 / ADM-7)

**Review date:** 16 December 2026  
**Disposition:** automated integrated acceptance PASS for its bounded scope;
formal Phase 3.5 exit **OPEN / BLOCKED**. No P4-F expansion authorized.

Reviewed main `5d1a58558ffe41aeb0763dc5b711c2cb7bae26f9`, merged PR #320; prior merged PR #319
`f6bb1c1595f3584976eec320ded69c5dea459cae`. This ledger supersedes the
historical NOT RUN entries in the F7 and ADM-7 ledgers only where the
specific tests have now executed. It does not amend requirements, promote
canonical stories, approve CRA-13/TDEV/CAP-OPP, or grant deployment authority.

## 1. Controlling scope and evidence classes

- [Original Phase 3.5 plan and E1–E7](phase3-5-plan.md#exit-criteria);
  [18 supplemental stories US-145–162](phase3-5-user-stories.md).
- [F7 integrated evidence](p35-f7-consolidated-acceptance.md),
  [F7a target validation](p35-f7a-target-host-validation.md),
  [F7b provider decision](p35-f7b-provider-verification.md),
  [F7c administrative ledger](p35-f7c-administrative-closure.md).
- [ADM-7 requirement ledger](p35-adm-7-integrated-acceptance.md):
  58 unique IDs, 54 mapped to merged package summaries, four unreconciled.
  The available project planning excerpt defines the package sequence,
  fixed denominator, target/provider decisions and Tkinter retirement
  decision; it does not provide the exact G3–G6 rows of the separately
  named P35_ADM_Development_Plan_v1. Do not equate 54 mapped with 54 accepted.
- The original plan explicitly defers complete privacy/deletion automation
  beyond existing owner contracts. The ADM extension planning excerpt
  likewise excludes comprehensive erasure automation. Neither is permission
  to expose withdrawn data, ignore currentness or activate destructive
  operations. Distinguish the bounded US-160 pending/incomplete contract
  from wider deployment/privacy release obligations.

PASS means the named check actually passed; FAIL means a check executed
and failed; BLOCKED means a specific missing prerequisite or unmet
criterion prevents closure; NOT RUN means the named check/review has not
been executed. A merged implementation and a passing CI test are evidence,
not a blanket scope waiver. Retain the five browser authorities, existing
owner boundaries, one supervisor/scheduler, PostgreSQL and the separate
native/terminal clients. No further architecture redesign recommended.

## 2. Verified CI and inspected artifacts

| Scope | Candidate head / run | Result |
|---|---|---|
| PR #320 Phase 0 | `92ae7d7734df631ad48a0e8223e0a87f01551bc0` / [49771354441](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49771354441) | PASS: shard 0 2500 passed/9 skipped, shard 1 2156 passed/8 skipped; aggregate passed; driver-free 1928 passed/696 skipped, acceptance-evidence passed; optional suitability-profile skipped |
| PR #320 ADM | same head / [49771354168](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49771354168) | PASS: frontend tests, TypeScript/Vite production build, real Chromium integration, real evaluation, both artifact publications |
| PR #319 Phase 1 | `ee731ed543597577d87eb3595425cce9d22785e1` / [49753189273](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49753189273) | PASS: actual Ollama application, registered local probe, Phase 4 drills, affect/intent and paired contention observations, F7 launcher/recovery |
| PR #319 target-model | same prior head / [49753190105](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49753190105) | PASS workflow; observational, not quality acceptance |

Phase 0 counts were read from actual job logs (jobs 153330655920,
153330655707, 153330655185). ADM jobs 153330654562 and 153330654141
succeeded including the explicit integration steps. #320 is test/docs/CI
only; GitHub comparison of the two merge commits contains exactly
`.github/workflows/adm-dashboard.yml`, `tests/adm_browser_acceptance.py`,
`tests/adm_live_evaluation_acceptance.py` and
`docs/p35-adm-7-integrated-acceptance.md`. Thus #319 Phase 1 is relevant
unchanged-runtime evidence, **not an exact #320 Phase 1 run**. Main has no
separate verified workflow result in the reviewed commit-run listing.
Before formal E7 acceptance rerun Phase 1 at the final reviewed candidate,
using its existing workflow_dispatch on an appropriate ref. Do not
substitute a previous head or invent a new run.

Downloaded these three ZIPs, recomputed SHA-256 against GitHub artifact
metadata and inspected their contents (not just upload success):

| Artifact | ZIP SHA-256 | Observed content |
|---|---|---|
| [ADM browser 16985568130](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49771354168/artifacts/16985568130) | `2bf27bb916110009ad45bbfba60598d251e5d590169cc96156c5e89db9e5ecd4` | Only adm7-browser.xml; 1 test, 0 failures/errors/skips; testcase 14.649 s |
| [ADM live 16985531355](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49771354168/artifacts/16985531355) | `3c445176e13d00056a74a717f8092bbd420af5b87054d3c3bc116475ecc474ad` | Only adm7-live-summary.json; candidate head matches #320; checkout `82b7353a4613a6ffc237c5094ee8c850b550f368`; comparison COMPLETED, cancellation CANCELLED |
| [F7 live 16977432411](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/49753189273/artifacts/16977432411) | `4231e1e6b3b206a513705011581b165e967731f5bbaaa1084b17f250a4421ebf` | Only p35-f7-live.json and XML; candidate head matches #319; checkout `f6938d8a21105accb37eca94a1aa1932d5f91803`; 1 test, no failures/errors/skips; all nine internal gates PASS |

Synthetic PR checkout SHA and candidate head are distinct. These
three artifacts contain bounded metadata/timing or successful JUnit
evidence, not raw conversation ZIPs, prompts, DSNs, key values or
reviewer transcripts. This is not a full Git history secret scan or
independent reexecution of the underlying workload. Preserve only
sanitized results and digests here; GitHub artifacts expire.

### What the live evidence actually demonstrates

F7: authority_admin, budget_and_lifecycle, cleanup,
consent_and_cancellation, launcher, paired_observation,
real_model_and_restart, shutdown and worker_recovery all PASS. The
actual detached runtime, real text worker, persisted responses, budget
denial and recovery were exercised. The report explicitly records
`full_phase_acceptance=false`, `cloud_live=BLOCKED`,
`target_host_thresholds=NOT_AGREED`, `physical_contention=NOT_RUN`,
and `queue_wait_ms=null`. Two CI pairs only, qwen2.5:0.5b, ERROR/no
collector vs DEBUG/collector, not full tracing disabled. No target SLA.

ADM browser: the actual built UI runs against HTTP/WebSocket/Unix IPC
and PostgreSQL; five authority sessions, runtime lock denial, diagnostic
level, lifecycle, scoped reads and consent withdrawal verified. Worker
child, credential backend and gateway are synthetic; real desktop
Secret Service and every owner edit workflow are not exercised.

ADM live: actual isolated local Docker PostgreSQL and Ollama,
operator HTTP to controller and child, separate model-only preference
recall cases and cancellation. Both cases have verified bundles, passing
contract and scripted behavior checks, 7 delivered and timed responses
each. These are CI technical metrics, not target performance or quality:

| Model | Delivered/timed | Median ms | p95 ms | Mean words | Quality review |
|---|---:|---:|---:|---:|---|
| qwen2.5:0.5b | 7/7 | 1514.06 | 2888.81 | 14.57 | Pending |
| qwen2.5:1.5b | 7/7 | 2505.73 | 4612.88 | 17.29 | Pending |

Two review cases are REVIEW_INCOMPLETE_OR_INVALID because independent
review is unfinished; natural_quality_accepted is null, no winner.
One cancellation case ended CANCELLED. The test checks exact runtime
lock release and owned Docker resource names; it does not prove a
model was actively executing at cancellation or globally reserve GPU.
Neither the live comparison nor browser report is the actual target
desktop or a representative full adaptive behavioral comparison.

## 3. Original E1–E7 reconciliation

The middle column is the bounded automated evidence verdict; the last
two columns track the complete gate, not a second set of CI results.
E1–E3 are ready for a bounded final evidence review; no automatic
requirement promotion. Honest NOT_RECORDED fields are not failures
merely because a measurement was never produced. If an original
requirement specifically demands that observation, resolve it explicitly.

| Gate | Bounded evidence | Complete gate | Remaining condition |
|---|---|---|---|
| E1 scope/authority | PASS: real F7 and browser authority separation, actual owner consent/revocation, stale/replay/negative suite; `test_p35_f1_inspection.py` inactive-role and audit failure regressions | NOT RUN | Review complete original criteria including authorized inactive reads, all relevant role/grant surfaces and credential redaction; real desktop protected-store tests under C4 separately. No production erasure required by E1 itself. |
| E2 trace/CLI | PASS: F2 trace/query/CLI, F4 dispatch/accounting, F7 actual collected trace and ADM-3A/B and 6A owner regressions | NOT RUN | Representative real CLI text/JSON/filter/correlation and late cognition/tool trace review on final host; resolve specifically required missing instrumentation, no reconstructed reasons. |
| E3 state inspection | PASS: F2b consent/lineage, F5d correction, ADM-5A/B projections and real browser private withdrawal | NOT RUN | Review representative populated historical and current state across the named domains, including distinct intended versus expressed affect; missing historical values must remain unknown. No forced new emotion inference. |
| E4 model management | PASS: two local workload profiles and actual registered Ollama, fake OpenAI text/schema, revision/fallback/denial/restart, protected-store contract tests | BLOCKED | Operator selected local-only development scope (C2 below); verify actual configuration and record F7b declaration. Actual desktop Secret Service evidence remains outstanding. Cloud-live NOT RUN, deferred until explicitly enabling a supported provider. |
| E5 budgets/responsiveness | PASS: owner reservation/quota/P0 headroom and retry/reconcile tests, CI paired observations | BLOCKED | Operator deferred final target-host validation (C3 below); hardware and workload model selection are not final. Preapproved thresholds, F7a run, full tracing on/off, measured provider/model queue and representative registered P0/P1/P2 contention remain unmet; satisfy or explicitly amend measurement contract before accepting. Document remaining scope/metric limits (operation/nonmodel/global/legacy budgets, alerts, rate/currency), not silently waive. |
| E6 admin/launcher | PASS: actual F7 launcher/goal/receipt/restart/recovery, native smoke, ADM browser/IPC/owner reads and selected controls | BLOCKED | Manual target workflow including goal create/priority/status, configuration, private correction, individual grants/safe retry/health and real worker progress. Browser is not complete native parity; retain native/CLI until required workflows demonstrably available. |
| E7 regressions/evidence | PASS: #320 Phase 0/ADM, #319 Phase 1 and verified F7/ADM artifacts | BLOCKED | Complete E1–E6, exact final Phase 0/1/ADM evidence, original ADM matrix and dispositions, human review where required, target evidence and explicit scope decisions. Review changed/public files for prohibited data before sign-off. |

No new executed technical failure was found in the reviewed merged CI
artifacts. NOT RUN is not a claim that the underlying unit/owner tests
were skipped. E1–E3 are bounded evidence ready for review, not signed
formal PASS. The four blocked gates are not repaired by adding another
generic dashboard or scheduler.

## 4. Supplemental story reconciliation (18/18 inventoried)

These are current bounded coverage/residual summaries; no canonical
implementation matrix changes. Existing source-story criteria remain
authoritative.

| Story | Current evidence / merged owner path | Remaining acceptance |
|---|---|---|
| US-145 | F1/F1b scoped role, consent, deny/audit/inactive; F7, ADM browser | E1 complete scope review |
| US-146 | Bounded collection, filtering, drop/cursor and live threshold, diagnostic retention owner | E2 representative trace and retention scope; raw payload separate privilege, not compulsory unrestricted capture |
| US-147 | F2a/c causal trace and F4d actual dispatch accounting; ADM-3A/B | Actual late work, missing dependency/queue/timing evidence where required |
| US-148 | F2b owner-qualified currentness, ADM persona state/history and private read | Representative populated inspection, expression not inferred, history gaps explicit |
| US-149 | F2/F5, ADM execution and workflow graphs | Representative real background/worker and checkpoint review |
| US-150 | Installed persona CLI, bounded text/JSON, isolated terminal review | Final host CLI parity/trace verification |
| US-151 | F6 and F7 actual detached restart/worker recovery; ADM browser close independent | Actual intended deployment/worker health and stop/restart |
| US-152 | F3/F7 local model, fake cloud; ADM protected credential rotation | Local-only scope selected; verify actual config and record F7b declaration; actual Secret Service; future cloud verification deferred |
| US-153 | Revisioned profile/capability/workload/privacy owner, separate local workload profiles | Configured target policies and negative probes; no implicit TDEV |
| US-154 | Versioned route modes, eligibility, revision/revocation and restart | Review target fallback/revocation, no adaptive-quality claim |
| US-155 | F4d and ADM budgets, observed usage vs reserve and context characters | Required rate/currency and per-category token provenance where available, unknown not zero |
| US-156 | F4 owner reservations and hard limit, P0 headroom, ADM budget controls | E5 target deferred by operator; remaining quota/soft alert scope review |
| US-157 | F5b1/b2 goals and pairwise arbitration; F7 actual approval/readback | Representative admin-origin worker/P0/P2 scheduling and priority UI; browser goal page is read-only |
| US-158 | F5 config/cancel, F7c2b stable shared role revision, F7c individual Procedure/research/synthesis/publishing withdrawal, bounded specialized retry | Confirm target role/policy, remaining research/synthesis retry ingress and grant renewal decisions; no role permission inferred |
| US-159 | Native UI + browser foundation, diagnostics, configuration, execution, F7 actual runtime | Target-host workflow and explicit Tkinter retention/retirement decision |
| US-160 | F5d exact correction/retraction/dismissal/rejection/pending erasure, F7c scoped governance and known-source exclusion/remediation | Verify truthful pending/incomplete states and withdrawal fences, agree bounded development data handling; do not activate destructive transaction |
| US-161 | F5c cancellation/reconcile, F7 recovery, F7c global aggregate health and specialized Procedure retry, ADM worker/monitor | Target worker progress, actual role/capability controls, outstanding specialized retry and global vs process measurements |
| US-162 | F7/ADM integrated tests and inspected evidence | All seven gates and operator final decision |

### Administrative and retention residuals: corrected scope

F7c2b replaced the earlier missing stable-role contract with the shared
versioned definition owner and role revision fences. F7c2a/3b added
individual research/synthesis and publishing withdrawal; F7c3c added
specialized Procedure retry and distinct trusted global aggregate health.
Do not reopen those implemented owners merely because an older residual
table predates them.

F7c3d–17f added scoped diagnostic retention, Memory identity/preparation,
governance review/hold policy and known-edge source withdrawal,
owner-mediated remediation and late-write fences. The
[direct owner effects](p35-f7c3d14-atomic-memory-owner-effects.md) remain
reserved/rollback-only: ten insertion barriers plus unconditional deferred
bundle commit denial. The latest
[17f residuals](p35-f7c3d17f-derived-shared-remediation.md) explicitly
leave unrepresented/digest-only provenance, direct goal/status/selection
and task priority authority, consumer-local copies, inherited shared
adaptation-chain pins, active external work and external/backup/restore
release evidence unresolved.

**Recommendation for owner decision:** stop the open-ended comprehensive
erasure implementation workstream for this local synthetic development
checkpoint, retain every fail-closed fence and pending-request truthfulness.
The original plan already defers complete deletion automation beyond
existing owner contracts, so do not make a new general erasure engine a
prerequisite merely for debugging. Explicitly document intended development
data, permitted scopes and remaining P0 privacy/currentness obligations;
review any concrete safety failure as a blocker. Do not declare complete
propagation, physical erasure, legal compliance, general deployment
readiness or approve destructive activation. Keep wider canonical
US-015/118/120/121 and retention/backup/provider/restore release
requirements open as applicable. This recommendation is not an approved
new scope decision or permission to process private third-party data.

### ADM migration disposition

The 15 implementation PRs #305–319 and integrated acceptance PR #320
are merged; ADM-0 is planning/baseline reconciliation, not an additional
implemented requirement. All 58 IDs accounted for, four exact G rows
missing, no 58/58 certification. Browser/terminal behavioral run support
exists but browser-hosted chat, completed human-score refresh and
process-restart live reattachment are absent. Worker live diagnostic
threshold adjustment, general adaptive/passive/dependency telemetry,
first-token timing, older numeric affect/relationship samples and exact
shared physical utilization also have documented gaps. Decide each against
the original requirement, not a new wish list. The human-review packet
workflow remains available in the existing terminal CLI; it is not
equivalent to a browser result refresh.

**Retain Tkinter and developer CLI** for now. This is a recommendation,
not a retirement decision. The merged native/admin paths include exact
goal approval, private correction, stable role, grant withdrawal, retention
and trusted reconciliation operations not all available in the browser.
The dashboard acceptance test checks application control navigation,
not full native form parity. Remove Tkinter only following explicit
operator approval and required workflow parity or explicit alternate
owner-authorized CLI paths. Do not weaken authorization to obtain parity.

## 5. Bounded closure checklist and next action

No additional implementation package is authorized by this review. Prefer
existing runbooks and a finite residual decision register rather than
another indefinite F7c branch.

| Closure item | Owner / required outcome | Status |
|---|---|---|
| C1 Original plan | Retrieve original 58-row ADM plan including G3–G6; review 54 existing mappings and all partial rows; record PASS/FAIL/BLOCKED/NOT RUN and disposition, not inferred wording | BLOCKED — original matrix absent |
| C2 Provider | Record operator's local-only development scope with F7b declaration and verify actual configuration; preserve optional future provider onboarding through admin UI | DECISION RECORDED — config/declaration NOT RUN; cloud-live deferred |
| C3 Target protocol | Reopen when intended hardware and workload models are chosen; approve limits and use F7a inventory/validate/run; resolve actual queue/tracing/P0–P2 measurement gaps | OPERATOR-DEFERRED — target measurement NOT RUN; original E5 remains BLOCKED |
| C4 Local deployment | Execute original E1–E3 representative checks and ADM-7 M01–M06/M09–M10 (incl. actual desktop keyring, worker progress, role/goal/correction/admin UI/CLI) on intended isolated synthetic host; record gaps | NOT RUN |
| C5 Behavioral quality | ADM-7 M07/M08: actual full/model-only comparison as required, terminal interactive human/goal injection, two independent blind reviews and adjudication, real in-step cooperative cancel | NOT RUN |
| C6 Residual decisions | Resolve specific telemetry, quota, retry/grant/priority, data handling and native parity gaps; approve narrow scope only explicitly; preserve erasure safety/retention blockers | BLOCKED — owner decisions and targeted evidence absent |
| C7 Final gate | Final reviewed commit Phase 0/1/ADM and applicable target benchmark, verify safe artifacts and exact heads, then sign original E1–E7 + ADM ledger with operator | BLOCKED — C1–C6 unresolved |

### Operator decisions — 16 December 2026

- **C2 — local-only development scope.** The operator explicitly chooses to leave OpenAI and other external APIs as optional providers to add later through the administration UI. Preserve the existing provider-neutral registry, restricted OpenAI adapter, protected credentials, revisioned workload routing and budget/privacy/authorization gates. Do not remove implemented support, invoke a cloud API, request a key or enable an automatic cloud fallback. New providers require compatible adapters and individual verification; a generic endpoint field alone does not establish support. Cloud-live stays NOT RUN/deferred; record the existing F7b ACCEPT_LOCAL_ONLY declaration locally and verify the actual development configuration before treating the scope as verified. No production config was changed by this review.
- **C3 — final hardware acceptance deferred.** The present host is a development machine, not the selected target deployment. The operator will adjust the budget for a new machine later. Do not select hardware, set production latency/throughput/RAM/VRAM thresholds, or run the formal F7a target protocol now. Development-machine measurements may be collected for debugging and comparative experiments, explicitly labelled observational and non-acceptance. Reopen C3 after hardware and representative model configurations are selected; do not retroactively derive approved thresholds from those observations.
- **Model selection remains experimental.** Various Qwen models have already been used; the operator intends to evaluate newer Qwen models and specialized models for different workloads later. No final model, release timing, quantization, workload assignment, or hardware requirement is approved here. Reuse configurable workload profiles and existing model comparison/review harnesses; no hardcoded model choice or new routing architecture. Model quality and performance claims remain evidence-specific.

These are explicit scope/scheduling decisions, not a PASS for cloud-live or target performance and not approval to amend the original E1–E7 exit criteria or expand P4-F. The F7b local-only decision is recorded in this ledger, not a locally generated protocol/report. C3's deferral does not waive E5/E7. If a distinct development-only exit is desired before target purchase, it requires explicit reviewed acceptance of the revised gate scope and preservation of the original deployment gates.

Recommended order: recover the original ADM plan (C1), complete bounded C4 development-machine manual checks and C5 behavioral comparisons with existing available models as useful, and reconcile concrete C6 limitations. C4/C5 observations on the development host are not final target-host evidence. Record F7b local-only declaration/configuration when feasible; defer C3 target validation and final C7 until applicable gates are resolved or explicitly amended. Do not request
credentials here, invent target hardware or select latency limits after
seeing results. F7a is not full queue/tracing/physical-contention proof;
a bounded measurement acceptance change requires explicit review rather
than quietly changing the denominator. No new cloud calls, target-host
inference, destructive operation, architecture changes or production
tests were performed for this documentation review.

**Final decision: NO-GO for formal Phase 3.5 exit / P4-F expansion.**
GO for bounded development-machine validation, model experiments and narrow
acceptance corrections using existing owners. Final target-host validation
and live external-provider verification are deferred per operator decision. Preserve all independent
earlier-phase, B15/G/C07, privacy and TDEV/CAP-OPP gates. A development
checkpoint can be accepted only by explicitly resolving the controlling
criteria; merge of this review will not itself change any gate.

Rollback: remove this documentation-only ledger and its index links;
no state, migrations, runtime or tests are changed.
