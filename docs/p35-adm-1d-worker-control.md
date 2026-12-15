# P3.5-ADM-1D — Registered worker configuration and control

Baseline: `ed7ac7a7067e7484225a3cb6d0f16bbcccc5d3e2` (merged ADM-1C,
PR #307). Scope: ADM-B6 only.

## Requirement and existing gap

ADM-B6 (medium priority) requires showing and changing supported registered
worker settings with validation and a safe bounded restart/drain of the target
role, without unauthorized claim replay, unregistered roles or unrelated service
shutdown. F6a already owns Linux child processes, startup configuration,
cooperative stop, restart backoff, inherited ownership locking and recovery.
ADM-1C exposes worker liveness but cannot change a specific role.

The smallest supported setting is **enabled for the current supervisor instance**.
The existing trusted `PERSONA_LOCAL_WORKERS` startup allowlist remains
authoritative. The UI shows all ten registered roles, distinguishes opted-in
from unconfigured, and permits temporary disable/drain, enable and graceful
restart only of a startup-configured role. It does not activate optional roles
that the operator did not opt into. No new persistent configuration store,
worker roles, per-role process-count knobs, model configuration, operation
scheduling, claims or resource-pool changes. No change to owner permissions.

## Ownership and protocol

`local_runtime.Supervisor` owns the current enable settings and pending drain
deadlines in its existing serialized selector loop. Only the supervisor
touches its actual child Popen handles. `local_transport.worker_control`
uses the existing private 0600 same-UID socket, fixed action/change shape and
bounded request/response transport. No paths, PIDs, arguments, executable
names, arbitrary environment settings or force-kill parameters from clients.

`GET /api/v1/admin/runtime/status` retains existing fields and adds
`worker_control`, a typed snapshot containing supervisor epoch and all
registered role observations. Older/invalid/unavailable owner data produces
null, not fabricated control eligibility. Each role includes startup-configured
and current-enabled flags, process liveness, revision, state, bounded observed
drain/cooldown time, recent start-attempt count, and last drain-timeout evidence.
The epoch is unique to each supervisor; role revisions advance for accepted
changes and owner start/drain transitions. Revisions are decimal strings.

`POST /api/v1/admin/runtime/workers/action` accepts exactly:

```json
{
  "role": "memory",
  "action": "restart",
  "expected_epoch": "<uuid from current supervisor snapshot>",
  "expected_revision": "1",
  "confirmed": true
}
```

Allowed actions: enable, disable, restart. Role names must be registered.
The existing operator session and exact Origin/Host/JSON requirements apply.
Inspection, application and lifecycle sessions cannot perform process controls.
Confirmation must be a strict boolean. The React confirmation preserves the
exact observed epoch/revision; stale or ineligible confirmations cannot be
silently updated. The supervisor independently checks both fences.

`ACCEPTED` means a configuration change/stop request was accepted, not
that a child exited, restarted, finished a task, or canceled an effect.
`NO_CHANGE` is a harmless no-op. `STALE`, `BLOCKED`, `SIGNAL_FAILED`,
`BUSY`, `UNKNOWN`, and `UNAVAILABLE` remain distinguishable.
The facade shares its existing local action mutex with runtime management;
the supervisor serializes control from other same-UID clients. Transport
timeout is three seconds and no command is retried automatically. Observe
current status before a new explicit action. Closing a dashboard/session
does not implicitly enable, disable, cancel or restart workers.

## State transitions and safety

- Disable an enabled role: set desired enabled=false; if alive, signal only
  that owned child cooperatively and show DRAINING until observed exit.
  The automatic maintenance loop does not respawn a disabled role.
- Enable a configured disabled role after exit: resume existing supervisor
  maintenance; retain restart attempt history and cooldown.
- Restart a configured enabled live role: request cooperative stop once and
  show RESTART_PENDING. A replacement may start only after observed exit
  within the drain window, and is subject to existing backoff and the same
  five-starts-per-60-seconds restart limit. Do not clear cooldown/history.
- A ten-second deadline bounds pending drain/replacement admission. If exit
  was not observed within that window, disable automatic replacement and mark
  DRAIN_TIMEOUT while the old child remains alive. Keep timeout evidence after
  exit. No late automatic restart, force escalation or blocking wait in the
  control loop; after exit an operator may explicitly enable again.
- Signal failure leaves the desired setting/revision unchanged. Commands
  during target drain or global supervisor shutdown are blocked. Existing
  whole-runtime graceful/explicit forced shutdown behavior remains controlling.

Worker process liveness is not a task/operation heartbeat, progress, claim
eligibility, model readiness or proof that effects stopped. A cooperative
signal requests the existing worker loop to exit; an already admitted
operation can finish or recover under existing lease/effect fences.
No database operation state, lease, outbox, claim status, retry or cancellation
is modified by this adapter. In particular disabling text may delay recovery
because that role also reaps stale operations; the UI explicitly warns about it.
Do not start a second supervisor or use a saved PID to replace a slow child.

Overrides live in the supervisor's memory for its lifetime (including across
dashboard/browser disconnects). Restarting the runtime restores the trusted
startup allowlist. Persisting a modified deployment configuration or enabling
unconfigured optional roles requires editing existing trusted environment and
a deliberate runtime restart; no new web credential/configuration store.

## Validation and rollback

| Criterion | Test/evidence |
|---|---|
| Registered settings, enabled/configured distinction and validation | Python typed contract/owner tests; frontend eligibility tests |
| Safe isolated target drain/restart, no late replacement | Deterministic clock and child tests; real same-UID socket with isolated owned subprocesses |
| Stale epochs/revisions, no forced controls or automatic replay | Owner/transport tests; strict HTTP confirmation and negative requests; frontend stale-confirmation tests |
| Preserve existing restart rate, other roles, and ownership lock | Cooldown/no-reset tests and real child/IPC tests |
| Separate authorities | Operator HTTP test and extended actual application/inspection/lifecycle integration tests |
| Actual registered worker and persistent runtime | Existing opt-in isolated F7 live test now drains/enables/restarts text and checks supervisor identity, application session and existing configuration |

Run:

```sh
pytest -q tests/test_admin_worker_control.py tests/test_admin_worker_http.py \
  tests/test_admin_runtime.py tests/test_admin_runtime_http.py \
  tests/test_admin_web_launcher.py tests/test_p35_f6a_local_runtime.py
cd dashboard
npm test
npm run build
```

The supervisor/control tests do not require Psycopg; the HTTP test module
retains the established dependency guard because the existing API imports
Psycopg. The existing PostgreSQL integration and isolated F7 live workflow
run with their configured disposable DBs and explicitly approved local provider
only. No production service or private database was started by development.
No existing test or CI gate was removed.

Local evidence: Node v22.16.0 ran both new worker frontend tests successfully
with exact Git blob hashes `51ad3964c685964641ce819dcf79a5c58958d7d4`
(workers.ts) and `d7a08bdb91db9b41bc2f1bea17059955df60223b`
(workers.test.ts). Full repository checkout was blocked by DNS, Psycopg is
not installed; Python integration and production frontend build remain
unexecuted locally. Candidate CI and manual browser observation required.
No migration. Rollback removes this additive worker protocol and adapter
after gracefully restarting into the prior supervisor; existing data,
startup configuration, CLI and Tkinter remain unchanged. The older supervisor
does not support target-role controls and the new UI reports unavailable.

Disposition: ADM-B6 implemented, BLOCKED on exact-head CI and browser
acceptance, no independent gate closure or deferred-feature expansion.
