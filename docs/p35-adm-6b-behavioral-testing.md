# P3.5-ADM-6B — Behavioral testing and model comparison

Baseline: merged ADM-6A, 3314892e23d6e379f2437304b682a1af573c563e.
Scope: DBG-G3–G6 (four remaining G-area requirements). The supplied planning
excerpt names the package but does not contain the exact wording of those
four rows. The mapping below is the implementation proposal, not acceptance
of an unavailable requirement definition.

| Proposed area | Candidate implementation | Evidence / remaining work |
|---|---|---|
| Interactive review | Existing human and goal-injection harness via the lock-protected terminal entry point, linked from dashboard | Browser-hosted chat not implemented; terminal owns stdin and private transcript |
| Predefined behavioral testing | Operator-only fixed dialogue and preference-recall scenarios, one model, model-only or full | Synthetic real-host harness; deterministic and model-dependent checks remain separate |
| Model comparison | 2–5 distinct local Ollama models, full/model-only/both, same thinking setting; randomized existing sequential comparison | One fresh database per case; existing packets, scorecards and bundle integrity |
| Results and diagnostics | Metadata-only case table, explicit missing evidence, measured median/p95, delivery/timing counts and initial review-packet status | Human review/adjudication remains existing terminal workflow; no automated winner or quality acceptance |

## Operator workflow

Start the existing dashboard from a trusted source checkout with
`--enable-evaluation`. It is disabled by default; local operator credentials
only, no inspection/application/configuration authority. The dashboard can
remain available without starting the managed persona runtime. Stop that
runtime explicitly before tests. Requires Linux, Docker Compose v2 on the
local unix:///var/run/docker.sock socket, the installed repo dependencies,
and locally available Ollama models at http://127.0.0.1:11434. No model
download, arbitrary provider endpoint, DB DSN, path, scenario upload, shell
command or free-form browser transcript accepted.

POST start includes the exact fixed suite, 1–5 distinct bounded model IDs,
processing mode, thinking setting, client UUID and explicit confirmation.
One child per controller; reuse of current request UUID is idempotent and
changed payload is rejected. Existing artifact directory IDs never overwrite.
The existing Linux supervisor owner.lock is held by the runner and inherited
by the model-executing child; no managed supervisor in that runtime directory
can start concurrently. No stop/start/restart is performed by evaluation.
This is offline resource exclusion for the configured runtime directory, not
a global GPU reservation: the operator must exclude other local workloads.
A separate runtime directory or external process is not covered.

The child uses a restricted environment, no production DSN/key and no
.env.e2e. It provisions the existing disposable Compose template with a
random project, fresh password and random loopback port, derives the test
maintenance DSN, and invokes the existing direct E2E runner. Each model/mode
case creates and migrates a fresh persona database. One-model runs reuse
the same scenario variant and evidence parser. Comparison runs reuse the
existing runner and blind packet protocol. No domain semantics, production
DB migrations, registry configuration or scheduler changes.

Cancellation writes an exact current-run marker after explicit confirmation.
The scenario driver checks it between steps; comparison checks it before
each case. The in-flight model request is not forcibly killed, and setup and
teardown may take time. Cancelled or incomplete runs are not successes;
unstarted comparison cases are retained. The gateway's existing timeout
still applies. No automatic retry. An interrupted HTTP response is unknown;
poll existing status before repeating. The child runs independently of the
dashboard process; closing the browser or dashboard does not cancel it.
After a dashboard process restart, the old child remains excluded by the
owner lock but its live process handle is not reattached. Inspect the retained
local evidence directory; if a known still-running job needs cancellation,
the trusted operator may create its exact `cancel` marker. Do not remove the
owner lock or delete a retained Compose project to force a new test.

## Evidence and quality

Each run uses a private, new artifacts/adm-evaluation/<UUID> directory.
The API projects a fixed allowlist; it never exposes runner.log, prompts,
transcripts, full ZIP, reviewer notes, provider bodies, paths or model keys.
A missing/mismatched final process/result is UNKNOWN. A verified bundle can
still contain a failed or cancelled run. Compose volume deletion requires
verified publication and confirmed runner cleanup; otherwise the private
runner log identifies the retained project for operator recovery. No claim
of erasure or automatic recovery.

The browser table shows contract checks, scripted behavior checks, measured
median and nearest-rank p95 host response latency, number of delivered and
timed messages, mean reply words and initial review-packet state. Missing
metrics are unknown. Tokens are not recorded by this gateway. A model's
behavioral quality cannot be inferred from those metrics or a passing
contract. Use the existing two-independent-human blind scorecards, then
the existing review_natural_dialogue.py aggregate/status CLI. Only
case_XX.review.json and the matching blank scorecard go to blind reviewers;
do not send the model map, ZIP or private log. No automatic model winner.

Interactive testing:
```sh
python scripts/adm_behavioral_run.py --terminal-mode human --model qwen2.5:7b
python scripts/adm_behavioral_run.py --terminal-mode goal-creation --model qwen2.5:7b
```
If using a custom managed runtime directory, pass the identical trusted
--runtime-dir. The terminal mode takes the same owner lock and provisions
its own test container. It reuses existing journal publication marker and
conservatively retains the project on nonzero exit. Do not use real private
conversation text. Browser interactive chat and review refresh are not
implemented by this candidate.

## Validation / rollback

```sh
pytest -q tests/test_admin_evaluation.py tests/test_adm_behavioral_run.py \
  tests/test_model_comparison.py tests/test_mvp01e_behavioral_evaluation.py \
  tests/test_terminal_review_harness.py tests/test_admin_http.py
cd dashboard
npm test
npm run build
```

Tests cover strict requests, exact authority and confirmation, local Docker
configuration, inherited runtime lock, cancellation, private projection and
unstarted comparison inventory. Actual Docker/PostgreSQL/Ollama, browser
interaction, local cancellation latency and target-host resource exclusion
require integrated validation. No real provider invocation in authoring.
Local Node v22.16.0: all three new frontend helper tests passed, and strict
TypeScript 5.8.3 checking of evaluation.ts passed. Exact tested Git blobs:
evaluation.ts 34043db2e07037dd3c1f8796b18faee1a3e0a190;
evaluation.test.ts db69337e0c92592826805e53253b6ca9564281e9.
Full checkout blocked by GitHub DNS and local Psycopg unavailable; Python,
full React build and integrated execution require CI/host evidence.
No dependencies or migrations added. Rollback reverts the additive adapter,
runner and dashboard and the optional cancellation arguments; do not delete
retained evidence or restart the runtime while the evaluation lock is held.
Disposition: implementation candidate, not independently accepted. Exact
DBG-G3–G6 reconciliation, integrated manual/host acceptance, browser-hosted
interactive testing and review refresh remain open.
