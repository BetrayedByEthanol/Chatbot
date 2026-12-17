"""ADM-1C: trusted same-UID runtime facade, not a second supervisor.

Only the existing local_runtime CLI owns start/drain/restart and child
processes. Browser requests cannot supply arguments, paths, PIDs or env.
"""
from pathlib import Path
from datetime import datetime, timezone
import os
import subprocess
import stat
import sys
from threading import Lock
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from .local_runtime import Settings, SCHEMA_TABLES, _lock, _ready, check_dependencies, service_environment
from .local_transport import CONTROL_SOCKET, LocalUnavailable, control, runtime_directory, worker_control, exchange
from .local_worker import WORKERS
from .worker_control_contracts import WorkerChange, WorkerSnapshot, WorkerAction, WorkerOutcome, RegisteredRole

RuntimeAction = Literal["start", "stop", "restart"]
WORKER_STATES = ("PROCESS_ALIVE", "NOT_RUNNING", "SPAWN_FAILED", "RESTART_LIMIT")
ACTION_TIMEOUT = 60


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Dependencies(Contract):
    database: Literal["REACHABLE", "UNAVAILABLE", "NOT_CHECKED", "NOT_RECORDED"]
    schema: Literal["FEATURE_SENTINELS_PRESENT", "INCOMPLETE", "NOT_CHECKED", "NOT_RECORDED"]
    provider: Literal["MODELS_LISTED", "MODEL_NOT_LISTED", "UNAVAILABLE",
                      "REGISTRY_OWNER_PROBE_REQUIRED", "NOT_CHECKED", "NOT_RECORDED"]
    restore_startup: Literal["BLOCKED", "PREACTIVATION_READY", "NOT_CHECKED", "NOT_RECORDED"]
    missing_features: list[str] = Field(default_factory=list)
    restore_blockers: list[str] = Field(default_factory=list)


class RuntimeView(Contract):
    state: Literal["RUNNING", "DRAINING", "STOPPED", "UNAVAILABLE"]
    application: Literal["LISTENING", "DRAINING", "NOT_RUNNING", "UNKNOWN"]
    control_socket: Literal["REACHABLE", "ABSENT", "STALE", "UNAVAILABLE", "UNSAFE"]
    owner_lock: Literal["HELD", "FREE", "UNKNOWN"]
    observed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    active_requests: int | None = None
    uptime_seconds: int | None = None
    workers: dict[str, Literal["PROCESS_ALIVE", "NOT_RUNNING", "SPAWN_FAILED", "RESTART_LIMIT"]] = Field(default_factory=dict)
    configured_workers: list[str] = Field(default_factory=list)
    configuration: Literal["VALID", "INVALID"]
    startup_dependencies: Dependencies | None = None
    worker_control: WorkerSnapshot | None = None


class HealthView(Contract):
    configuration: Literal["VALID", "INVALID"]
    dependencies: Dependencies
    observed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    inference_probe: Literal["NOT_RUN"] = "NOT_RUN"


class ActionRequest(Contract):
    action: RuntimeAction
    confirmed: StrictBool


class ActionView(Contract):
    action: RuntimeAction
    outcome: Literal["COMPLETED", "NOT_COMPLETED", "UNKNOWN", "BUSY", "BLOCKED"]
    runtime: RuntimeView


class WorkerActionView(RegisteredRole):
    action: WorkerAction
    outcome: WorkerOutcome
    runtime: RuntimeView


BLOCKERS = frozenset({
    "RESTORE_QUARANTINE_ACTIVE", "RESTORE_QUARANTINE_CONFIGURATION_INVALID",
    "TOMBSTONE_ACTIVATION_GUARDS_NOT_VERIFIED", "AUDIT_ACTIVATION_GUARDS_NOT_VERIFIED",
    "RETENTION_SCHEMA_NOT_VERIFIED", "BUNDLE_CONSUMPTION_ACTIVATION_GUARD_NOT_VERIFIED",
    "OWNER_EFFECT_ACTIVATION_GUARD_NOT_VERIFIED", "RETENTION_GOVERNANCE_SCHEMA_NOT_VERIFIED",
    "RETENTION_BUNDLE_SCHEMA_NOT_VERIFIED", "RETENTION_OWNER_EFFECT_SCHEMA_NOT_VERIFIED",
    "RETENTION_CROSS_OWNER_SCHEMA_NOT_VERIFIED", "RETENTION_OWNER_REMEDIATION_SCHEMA_NOT_VERIFIED",
    "RETENTION_STARTUP_CHECK_UNAVAILABLE",
})


def _enum(value, allowed):
    return value if isinstance(value, str) and value in allowed else "NOT_RECORDED"


def _dependencies(raw):
    # Never serialize raw CLI, SQL, provider errors, paths, credentials or env.
    raw = raw if isinstance(raw, dict) else {}
    missing = raw.get("missing_features")
    blockers = raw.get("restore_blockers")
    allowed_features = frozenset(SCHEMA_TABLES) | {"cognitive_reflections.review_version"}
    return Dependencies(
        database=_enum(raw.get("database"), ("REACHABLE", "UNAVAILABLE", "NOT_CHECKED")),
        schema=_enum(raw.get("schema"), ("FEATURE_SENTINELS_PRESENT", "INCOMPLETE", "NOT_CHECKED")),
        provider=_enum(raw.get("provider"), ("MODELS_LISTED", "MODEL_NOT_LISTED",
            "UNAVAILABLE", "REGISTRY_OWNER_PROBE_REQUIRED", "NOT_CHECKED")),
        restore_startup=_enum(raw.get("restore_startup"), ("BLOCKED", "PREACTIVATION_READY", "NOT_CHECKED")),
        missing_features=[x for x in missing if isinstance(x, str) and x in allowed_features]
            if isinstance(missing, list) else [],
        restore_blockers=[x if x in BLOCKERS else "UNCLASSIFIED_BLOCKER"
            for x in blockers if isinstance(x, str)] if isinstance(blockers, list) else [])


def _nonnegative(value):
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


class RuntimeController:
    """One dashboard-local action mutex; ownership stays in supervisor lock."""
    def __init__(self, directory: Path, *, env=None, environment_loader=None):
        self.directory = runtime_directory(directory, create=True)
        self._env = service_environment(dict(os.environ if env is None else env))
        self._actions = Lock()
        self._environment_loader=environment_loader

    def _launch_environment(self):
        return service_environment(self._environment_loader()) if self._environment_loader is not None else self._env

    def _settings(self, env=None):
        try:
            return Settings.from_env(self._launch_environment() if env is None else env)
        except (OSError,ValueError, LocalUnavailable):
            return None

    def status(self):
        settings = self._settings()
        common = dict(configuration="VALID" if settings else "INVALID",
                      configured_workers=list(settings.workers) if settings else [])
        try:
            directory = runtime_directory(self.directory)
            raw = control(directory, "status", timeout=1)
        except (OSError, ValueError, LocalUnavailable):
            # A missing socket alone cannot prove stopped: workers may retain
            # the ownership lock or the supervisor may still be starting.
            endpoint = "UNAVAILABLE"
            try:
                directory = runtime_directory(self.directory)
                try:
                    info = (directory / CONTROL_SOCKET).lstat()
                except FileNotFoundError:
                    endpoint = "ABSENT"
                else:
                    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                        return RuntimeView(state="UNAVAILABLE", application="UNKNOWN",
                            control_socket="UNSAFE", owner_lock="UNKNOWN", **common)
                    endpoint = "STALE"
                fd = _lock(directory)
            except BlockingIOError:
                return RuntimeView(state="UNAVAILABLE", application="UNKNOWN",
                    control_socket="UNAVAILABLE", owner_lock="HELD", **common)
            except (OSError, LocalUnavailable, ValueError):
                return RuntimeView(state="UNAVAILABLE", application="UNKNOWN",
                    control_socket="UNAVAILABLE", owner_lock="UNKNOWN", **common)
            else:
                os.close(fd)
                return RuntimeView(state="STOPPED", application="NOT_RUNNING",
                    control_socket=endpoint, owner_lock="FREE", **common)
        return self._runtime_view(raw, common)

    def _runtime_view(self, raw, common):
        if not isinstance(raw, dict) or raw.get("type") != "runtime_status" or raw.get("state") not in ("RUNNING", "DRAINING"):
            return RuntimeView(state="UNAVAILABLE", application="UNKNOWN",
                control_socket="UNAVAILABLE", owner_lock="UNKNOWN", **common)
        workers = raw.get("workers")
        workers = {k: v for k, v in workers.items() if k in WORKERS
                   and isinstance(v, str) and v in WORKER_STATES} if isinstance(workers, dict) else {}
        state = raw["state"]
        try:
            worker_snapshot = WorkerSnapshot.model_validate(raw.get("worker_control"))
        except ValidationError:
            # Older supervisor or invalid metadata: do not infer controllability.
            worker_snapshot = None
        return RuntimeView(state=state, application="LISTENING" if state == "RUNNING" else "DRAINING",
            control_socket="REACHABLE", owner_lock="HELD",
            active_requests=_nonnegative(raw.get("active_requests")),
            uptime_seconds=_nonnegative(raw.get("uptime_seconds")),
            workers=workers, startup_dependencies=_dependencies(raw.get("startup_dependencies")),
            worker_control=worker_snapshot, **common)

    def diagnostic_status(self):
        from .diagnostic_level_control import LevelSnapshot
        try:
            return LevelSnapshot.model_validate(control(self.directory,"diagnostic-status",timeout=1))
        except (OSError,ValueError,LocalUnavailable):
            return None

    def change_diagnostic_level(self,change):
        from .diagnostic_level_control import LevelChange,LevelResult
        if type(change) is not LevelChange:
            raise ValueError("invalid diagnostic change")
        if not self._actions.acquire(blocking=False):
            return LevelResult(outcome="BUSY",snapshot=None)
        try:
            before=self.diagnostic_status()
            if before is None:
                return LevelResult(outcome="UNAVAILABLE",snapshot=None)
            try:
                raw=exchange(self.directory,CONTROL_SOCKET,{"action":"diagnostic-level",
                    "change":change.model_dump(mode="json")},timeout=3)
                result=LevelResult.model_validate(raw)
                if result.snapshot is None:
                    raise ValueError("missing runtime readback")
                if result.outcome in ("APPLIED","NO_CHANGE") and (
                    result.snapshot.epoch!=change.expected_epoch or result.snapshot.effective_level!=change.level or
                    int(result.snapshot.revision)!=int(change.expected_revision)+(result.outcome=="APPLIED")):
                    raise ValueError("level readback mismatch")
                return result
            except (OSError,ValueError,LocalUnavailable):
                return LevelResult(outcome="UNKNOWN",snapshot=self.diagnostic_status())
        finally:
            self._actions.release()

    def health(self):
        try:
            env=self._launch_environment()
        except (OSError,ValueError,LocalUnavailable):
            return HealthView(configuration="INVALID", dependencies=_dependencies({}))
        settings = self._settings(env)
        if settings is None:
            return HealthView(configuration="INVALID", dependencies=_dependencies({}))
        return HealthView(configuration="VALID",
            dependencies=_dependencies(check_dependencies(settings, env=env)))

    def execute(self, action):
        if action not in ("start", "stop", "restart"):
            raise ValueError("unsupported runtime action")
        if not self._actions.acquire(blocking=False):
            return ActionView(action=action, outcome="BUSY", runtime=self.status())
        try:
            before = self.status()
            if ((action == "start" and before.state == "RUNNING") or
                    (action == "stop" and before.state == "STOPPED")):
                return ActionView(action=action, outcome="COMPLETED", runtime=before)
            if before.state == "UNAVAILABLE" or (
                    action in ("start", "restart") and before.configuration != "VALID"):
                return ActionView(action=action, outcome="BLOCKED", runtime=before)
            if before.state == "DRAINING" and action in ("start", "restart"):
                return ActionView(action=action, outcome="BLOCKED", runtime=before)
            try:
                env=self._launch_environment() if action!="stop" else self._env
            except (OSError,ValueError,LocalUnavailable):
                return ActionView(action=action,outcome="BLOCKED",runtime=before)
            if action == "restart" and before.state == "RUNNING":
                # Avoid draining a live runtime when the trusted restart configuration
                # already fails its existing startup checks. The CLI repeats checks.
                settings = self._settings(env)
                if settings is None or not _ready(check_dependencies(settings, env=env)):
                    return ActionView(action=action, outcome="BLOCKED", runtime=before)
            try:
                # The CLI delegates stop to the same-UID control socket and
                # starts detached under the existing owner lock. No --force.
                result = subprocess.run([sys.executable, "-m", "persona_agent.local_runtime",
                    "--runtime-dir", str(self.directory), action],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    close_fds=True, env=env, timeout=ACTION_TIMEOUT, check=False)
            except (OSError, subprocess.TimeoutExpired):
                return ActionView(action=action, outcome="UNKNOWN", runtime=self.status())
            after = self.status()
            expected = "STOPPED" if action == "stop" else "RUNNING"
            outcome = ("COMPLETED" if result.returncode == 0 and after.state == expected else
                       "UNKNOWN" if after.state == "UNAVAILABLE" else "NOT_COMPLETED")
            return ActionView(action=action, outcome=outcome, runtime=after)
        finally:
            self._actions.release()


    def execute_worker(self, change: WorkerChange):
        if type(change) is not WorkerChange:
            raise ValueError("invalid worker change")

        def result(outcome, runtime):
            return WorkerActionView(role=change.role, action=change.action,
                                    outcome=outcome, runtime=runtime)

        if not self._actions.acquire(blocking=False):
            return result("BUSY", self.status())
        try:
            before = self.status()
            if before.state != "RUNNING":
                return result("BLOCKED", before)
            if before.worker_control is None:
                return result("UNAVAILABLE", before)
            try:
                raw = worker_control(self.directory, change, timeout=3)
                if (raw.get("type") != "worker_control_result"
                        or raw.get("outcome") not in ("ACCEPTED", "NO_CHANGE", "STALE",
                                                       "BLOCKED", "SIGNAL_FAILED")):
                    return result("UNKNOWN", self.status())
                common = dict(configuration=before.configuration,
                              configured_workers=before.configured_workers)
                after = self._runtime_view(raw.get("runtime"), common)
                if after.worker_control is None or after.worker_control.epoch != before.worker_control.epoch:
                    return result("UNKNOWN", self.status())
                return result(raw["outcome"], after)
            except (OSError, ValueError, LocalUnavailable):
                # Delivery may already have occurred. Never replay a command.
                return result("UNKNOWN", self.status())
        finally:
            self._actions.release()
