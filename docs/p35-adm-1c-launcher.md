# P3.5-ADM-1C — Dashboard launcher and runtime management

Baseline: `241ed024fcef90237c8b7c3fa6f3b527172c5945` (merged ADM-1B, PR #306).
Scope: ADM-A5, ADM-B1–B5 from the Phase 3.5 Admin & Debug Tools Development Plan
v1.0. No new runtime supervisor, worker scheduler, database owner or migration.

## Requirement mapping

| ID | Existing authority / gap | ADM-1C acceptance evidence |
|---|---|---|
| ADM-A5 | F6a detached CLI/supervisor; F6b native client; ADM-1B factory lacked launcher | Independent `persona-admin-web --start-runtime`; real loopback launcher smoke, attach to existing supervisor, browser/adapter closure does not stop runtime |
| ADM-B1 | `local_runtime.main`, supervisor drain and restart | Fixed start/stop/restart facade and explicit confirmation; CLI delegation tests; actual isolated F7 start/restart/stop and persisted configuration checks |
| ADM-B2 | Same-UID control, private runtime directory and inherited owner flock | Observe socket and lock separately; reject unavailable/unsafe takeover; reuse live supervisor; duplicate start and stale/held-lock tests |
| ADM-B3 | `Supervisor.status` (liveness only) | Runtime/application/worker status, observed UTC timestamp, explicit missing/unknown measurements; no progress inference |
| ADM-B4 | `check_dependencies`, restore guards, legacy Ollama inventory and registry eligibility | Separate recorded startup snapshot vs explicit current check; sanitized bounded owner checks; no automatic inference; test fixed health vocabulary |
| ADM-B5 | F6c `lifecycle_admin`, application host and exact approval contracts | Separate authenticated lifecycle session, bounded list, exact preview/approve/receipt, switch/depart/return, generation fences and server-held successor; actual PostgreSQL owner + Unix socket tests |

ADM-B6 (worker-specific settings and safe role control) remains ADM-1D.
Model/provider edits, actual model probes and hardware telemetry are not added.

## Launch

Install runtime and frontend prerequisites from a trusted checkout:

```sh
python -m pip install -e '.[test,admin-web]'
cd dashboard
npm ci
npm run build
cd ..
```

If the checkout does not contain a lockfile, use the existing ADM-1B documented
npm install command and record the lockfile/reproducibility blocker.

Configure the existing runtime via `PERSONA_APPLICATION_DSN`,
`PERSONA_MODEL_ROUTING`, `PERSONA_APPLICATION_MODEL` (legacy mode),
`PERSONA_LOCAL_WORKERS`, and the usual `PERSONA_RUNTIME_DIR` as appropriate.
For inspection and initial lifecycle login, set the trusted
`PERSONA_INSPECTION_INSTANCE_ID`; `PERSONA_INSPECTION_DSN` is optional and
defaults to the configured application DSN. Use the existing trusted local
session issuer for inspection/application credentials. No credential is passed
in a command-line argument or URL.

One command explicitly starts or attaches to the existing supervisor and
serves the dashboard:

```sh
persona-admin-web --start-runtime
```

Omit `--start-runtime` for a dashboard-only launch (including invalid/missing
runtime configuration); add `--no-browser` for manual navigation. The optional
`--runtime-dir`, `--dashboard-dir` and `--port` are trusted terminal arguments,
not HTTP controls. Default build path is dashboard/dist under the source
checkout; for other installations supply the actual trusted asset path.
Linux private same-UID runtime transport is required.

The launcher pre-binds numeric IPv4 loopback, refuses an occupied port and
runs one Uvicorn process with bounded WebSocket transport, no proxy headers,
and no access logging. It opens the default browser only after server startup
unless explicitly disabled. No background dashboard process or new
supervisor is introduced. If explicit runtime startup fails, the dashboard
still serves operator health/status. The runtime survives browser closure,
logout and dashboard server shutdown. Ctrl-C stops the dashboard server,
not the detached runtime. There is no implicit schema migration, data reset,
persona presence event or database/provider shutdown. Tkinter and developer
CLI remain available.

## Separate authority boundaries

At launch a random local operator credential is shown once in the interactive
trusted terminal, with only its digest retained by the server. It is not
printed to noninteractive output, passed to the supervisor or stored on disk.
Operator login creates the existing 15-minute opaque HttpOnly browser handle;
the operator bearer is not stored in the session. The operator may re-enter
the terminal-issued credential while that launcher is alive. Launcher restart
invalidates these browser handles and rotates the bootstrap credential.

The browser explicitly chooses one of three scopes:
- Operator: deployment status, dependency checks and fixed graceful process
  actions. No inspection, lifecycle, user, provider or SQL authority.
- Inspection: existing metadata/diagnostic access to the configured instance.
  Inspection never changes selection/presence and does not become an operator.
- Lifecycle: existing authenticated application bearer and initial configured
  selected instance, then owner-issued switch successor. No process control.

The existing application/rename API from ADM-1A remains separate and unchanged
in authority. Each session has a fixed kind. The prior Host/Origin checks,
strict bodies, no-store, CSP and session limits still apply. No credentials
in browser storage; current browser handle can be rechecked after a page reload.

## Runtime facade

`GET /runtime/status`, `GET /runtime/health`, and
`POST /runtime/action` under `/api/v1/admin` require operator authority.
Action body is exactly `{"action":"start|stop|restart","confirmed":true}`
(with one action value). No path, argv, PID, force or environment input.
The facade calls the existing `local_runtime` CLI through fixed argument
lists, stripped client environment, no shell and a 60-second subprocess
timeout. A process-local action mutex prevents overlapping actions from
the same dashboard. The existing supervisor ownership lock remains the
cross-process authority and prevents duplicate supervisors even with CLI
or another dashboard. Observed states are sampled, not atomic guarantees.
If a socket is absent/stale but the ownership lock is held, state is
UNAVAILABLE rather than STOPPED; an unsafe socket is never removed.
Restart of a running supervisor performs the existing dependency preflight
before requesting drain. No force-stop or automatic retry; the explicit
existing local CLI force path remains separate. Ambiguous failure reports
UNKNOWN and calls for observation before another explicit action.

Runtime state has its own wall-clock observation time. Worker observations
are process liveness only; configured roles refer to launcher environment,
not a new worker configuration authority. CPU/RAM/GPU and worker task
progress are not measured here. Status polling every five seconds only
queries the control socket/lock; current dependency checks are manual and
use the same trusted service environment as startup. Legacy provider check
means model inventory, registry means owner probe required; neither is
inference success. Inference probe is NOT_RUN (ADM-C7 covers actual probes).
Restore-blocker and schema-feature outputs are allowlisted; no raw errors.

## Lifecycle facade

`POST /lifecycle/list`, `/preview`, `/approve`, `/receipt` under the same
prefix require the distinct lifecycle session. They use the actual
same-UID application socket and its `LifecycleChange` contract. The
existing lifecycle owner authenticates and validates scope on each call,
including Background RETURN. List pages are bounded at 50. The UI displays
the selected instance/mode, generation and presence revision; refuses
unsafe JavaScript numeric revisions rather than rounding. Preview must
match exact change and source generation. Approval requires explicit
boolean confirmation, owner digest and browser/session-bound preview HMAC.
Stale or foreign targets fail owner checks. Historical receipts do not
grant renewed authority.

A successful SWITCH yields an owner-issued one-time successor credential.
The adapter validates the exact result/generation/revision and credential
metadata, retains the successor in the same live server-held browser handle,
rotates the preview nonce, and never forwards the raw bearer to the browser.
Owner reauthentication occurs on the next request. Browser expiry is not
extended. Concurrent logout/relogin cannot resurrect a removed handle.
If transport fails before one-time delivery, the switch may already be
committed; no automatic replay can recover the raw successor. Use the
existing trusted operator recovery/receipt path. On a browser reload with
the live handle, the dashboard resumes the successor scope; after handle
expiry/logout/launcher restart, re-provision an application credential and
configure the newly selected initial instance if necessary. Inspection scope
is not automatically widened by switch. This deliberately avoids a
persistent web credential store or a new selection authority.

## Verification

Run the new unit, transport and owner tests plus previous ADM-1A/1B tests:

```sh
pytest -q tests/test_admin_runtime.py tests/test_admin_runtime_http.py \
  tests/test_admin_web_launcher.py tests/test_admin_http.py \
  tests/test_admin_http_integration.py tests/test_admin_stream.py
```

Set TEST_DATABASE_URL to the existing disposable test database for owner
integration. The launcher smoke uses an actual loopback Uvicorn server and
existing supervisor socket with a fake worker/application; no live provider
calls. The existing isolated F7 acceptance also exercises the actual facade
start, duplicate prevention, restart and stop against its dedicated DB,
preserving configuration and authenticated selection. No existing F7
assertions or gates are removed. The no-Psycopg contract collection uses
the established dependency guard only in modules that require the driver.

The existing dashboard CI typechecks, tests cursor contracts and builds the
frontend. Manual browser interaction and target-host acceptance are still
required. Local repository checkout was blocked by DNS and Psycopg was
absent; no exact-head test execution is claimed here. CI results must be
reviewed before acceptance. No data migration is needed; rollback is removal
of this adapter/launcher, leaving the previous supervisor, Tkinter and CLI.
