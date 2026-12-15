"""ADM-B6 worker control contracts, cooperative state machine and real local IPC.

No database, provider, or actual domain operation is required by these tests.
"""
import os
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent import local_runtime as runtime
from persona_agent.local_transport import (
    APP_SOCKET, CONTROL_SOCKET, LocalUnavailable, control, exchange,
    runtime_directory, worker_control,
)
from persona_agent.local_worker import WORKERS
from persona_agent.worker_control_contracts import (
    DRAIN_SECONDS, WorkerChange, WorkerActionRequest, WorkerSnapshot,
)
from persona_agent.admin_runtime import RuntimeController

pytestmark = pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="Linux local IPC")
ENV = {"PERSONA_APPLICATION_DSN": "not-a-live-dsn", "PERSONA_MODEL_ROUTING": "registry",
       "PERSONA_LOCAL_WORKERS": "text,memory"}


class Child:
    def __init__(self):
        self.code = None
        self.signals = 0
        self.kills = 0
        self.fail_signal = False

    def poll(self):
        return self.code

    def terminate(self):
        if self.fail_signal:
            raise OSError("private failure")
        self.signals += 1

    def kill(self):
        self.kills += 1
        self.code = -9


class FakeApplication:
    def handle(self, raw):
        return {"type": "echo"}


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now


def row(snapshot, role):
    return next(worker for worker in snapshot.workers if worker.role == role)


def view(supervisor, role):
    return row(WorkerSnapshot.model_validate(supervisor.worker_snapshot()), role)


def command(supervisor, role, action, **changes):
    return WorkerChange.model_validate({
        "role": role, "action": action, "expected_epoch": str(supervisor.worker_epoch),
        "expected_revision": str(supervisor.worker_revisions[role]), **changes,
    })


@pytest.fixture
def owner(monkeypatch, tmp_path):
    clock = Clock()
    monkeypatch.setattr(runtime, "time", clock)
    children = {role: [] for role in WORKERS}

    def spawn(role):
        child = Child()
        children[role].append(child)
        return child

    supervisor = runtime.Supervisor(tmp_path, None, FakeApplication(),
        runtime.Settings("secret", None, True, ("text", "memory")), {}, spawn=spawn)
    supervisor.maintain()
    return supervisor, clock, children


def test_only_registered_and_startup_configured_roles(owner):
    supervisor, clock, children = owner
    snapshot = WorkerSnapshot.model_validate(supervisor.worker_snapshot())
    assert {worker.role for worker in snapshot.workers} == set(WORKERS)
    assert view(supervisor, "text").enabled
    assert view(supervisor, "procedure").state == "NOT_CONFIGURED"
    assert supervisor.change_worker(command(supervisor, "procedure", "enable")) == "BLOCKED"
    assert not children["procedure"]
    valid = command(supervisor, "text", "disable").model_dump(mode="json")
    for changes in ({"role": "unregistered"}, {"action": "kill"}, {"pid": 42},
                    {"expected_revision": 1}, {"expected_revision": "01"},
                    {"expected_epoch": "not-an-epoch"}):
        with pytest.raises(ValidationError):
            WorkerChange.model_validate({**valid, **changes})
    with pytest.raises(ValidationError):
        WorkerActionRequest.model_validate({**valid, "confirmed": 1})
    assert supervisor.change_worker(command(supervisor, "text", "disable",
        expected_epoch=str(uuid4()))) == "STALE"
    assert children["text"][0].signals == 0


def test_disable_is_cooperative_and_only_targets_selected_role(owner):
    supervisor, clock, children = owner
    text, memory = children["text"][0], children["memory"][0]
    change = command(supervisor, "memory", "disable")
    assert supervisor.change_worker(change) == "ACCEPTED"
    assert supervisor.change_worker(change) == "STALE"
    assert memory.signals == 1 and text.signals == 0
    draining = view(supervisor, "memory")
    assert draining.state == "DRAINING" and draining.process_alive and not draining.enabled
    assert supervisor.change_worker(command(supervisor, "memory", "enable")) == "BLOCKED"
    clock.now += 2
    supervisor.maintain()
    assert len(children["memory"]) == 1
    memory.code = 0
    supervisor.maintain()
    assert view(supervisor, "memory").state == "DISABLED"
    assert supervisor.change_worker(command(supervisor, "memory", "enable")) == "ACCEPTED"
    supervisor.maintain()
    assert len(children["memory"]) == 2
    assert view(supervisor, "memory").state == "RUNNING"
    assert view(supervisor, "memory").recent_start_attempts == 2
    assert children["text"] == [text] and text.signals == 0 and memory.kills == 0


def test_restart_requires_observed_exit_and_preserves_backoff(owner):
    supervisor, clock, children = owner
    first = children["memory"][0]
    change = command(supervisor, "memory", "restart")
    assert supervisor.change_worker(change) == "ACCEPTED"
    assert view(supervisor, "memory").state == "RESTART_PENDING"
    assert first.signals == 1
    supervisor.maintain()
    assert len(children["memory"]) == 1
    assert supervisor.change_worker(change) == "STALE"
    first.code = 0
    supervisor.maintain()
    assert view(supervisor, "memory").state == "BACKOFF"
    assert len(children["memory"]) == 1
    clock.now += 1
    supervisor.maintain()
    assert len(children["memory"]) == 2 and view(supervisor, "memory").state == "RUNNING"
    assert first.kills == 0
    assert supervisor.change_worker(command(supervisor, "memory", "enable")) == "NO_CHANGE"


def test_drain_timeout_never_kills_or_late_restarts(owner):
    supervisor, clock, children = owner
    first = children["memory"][0]
    assert supervisor.change_worker(command(supervisor, "memory", "restart")) == "ACCEPTED"
    clock.now += DRAIN_SECONDS
    supervisor.maintain()
    timed_out = view(supervisor, "memory")
    assert timed_out.state == "DRAIN_TIMEOUT"
    assert timed_out.process_alive and not timed_out.enabled and timed_out.last_drain_timed_out
    assert supervisor.change_worker(command(supervisor, "memory", "enable")) == "BLOCKED"
    clock.now += 120
    supervisor.maintain()
    assert first.signals == 1 and first.kills == 0 and len(children["memory"]) == 1
    first.code = 0
    supervisor.maintain()
    assert view(supervisor, "memory").state == "DISABLED"
    assert view(supervisor, "memory").last_drain_timed_out
    assert len(children["memory"]) == 1
    assert supervisor.change_worker(command(supervisor, "memory", "enable")) == "ACCEPTED"
    supervisor.maintain()
    assert not view(supervisor, "memory").last_drain_timed_out
    assert len(children["memory"]) == 2


def test_late_observation_of_exit_never_starts_delayed_replacement(owner):
    supervisor, clock, children = owner
    assert supervisor.change_worker(command(supervisor, "memory", "restart")) == "ACCEPTED"
    children["memory"][0].code = 0
    # The supervisor was not able to observe exit within the drain window.
    clock.now += DRAIN_SECONDS + 1
    supervisor.maintain()
    assert view(supervisor, "memory").state == "DISABLED"
    assert view(supervisor, "memory").last_drain_timed_out
    assert len(children["memory"]) == 1


def test_existing_restart_limit_cannot_be_reset_by_setting_changes(owner):
    supervisor, clock, children = owner
    for advance in (1, 2, 4, 8, 16):
        children["memory"][-1].code = 1
        clock.now += advance
        supervisor.maintain()
    assert len(children["memory"]) == 5
    limited = view(supervisor, "memory")
    assert limited.state == "RESTART_LIMIT" and limited.recent_start_attempts == 5
    assert limited.retry_after_seconds == 60
    assert supervisor.change_worker(command(supervisor, "memory", "restart")) == "BLOCKED"
    assert supervisor.change_worker(command(supervisor, "memory", "disable")) == "ACCEPTED"
    assert supervisor.change_worker(command(supervisor, "memory", "enable")) == "ACCEPTED"
    supervisor.maintain()
    assert len(children["memory"]) == 5
    assert view(supervisor, "memory").state == "RESTART_LIMIT"
    clock.now += 60
    supervisor.maintain()
    assert len(children["memory"]) == 6


def test_signal_failure_and_supervisor_drain_do_not_create_restart(owner):
    supervisor, clock, children = owner
    child = children["memory"][0]
    child.fail_signal = True
    change = command(supervisor, "memory", "restart")
    assert supervisor.change_worker(change) == "SIGNAL_FAILED"
    assert view(supervisor, "memory").revision == change.expected_revision
    assert view(supervisor, "memory").enabled and view(supervisor, "memory").state == "RUNNING"
    assert "private failure" not in repr(supervisor.status())
    child.fail_signal = False
    supervisor.request_stop()
    assert supervisor.change_worker(command(supervisor, "memory", "restart")) == "BLOCKED"
    assert view(supervisor, "memory").state == "SUPERVISOR_DRAINING"
    assert len(children["memory"]) == 1


def eventually(fn, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(.025)
    pytest.fail("worker observation deadline expired")


class LiveSupervisor:
    """Actual owned child handles and private socket; no model/DB process."""
    def __init__(self, path):
        self.directory = runtime_directory(path, create=True)
        self.lock_fd = runtime._lock(self.directory)
        self.app_server = runtime._listen(self.directory, APP_SOCKET)
        self.ctrl_server = runtime._listen(self.directory, CONTROL_SOCKET)
        self.children = {role: [] for role in WORKERS}

        def spawn(role):
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                pass_fds=(self.lock_fd,), close_fds=True)
            self.children[role].append(child)
            return child

        self.supervisor = runtime.Supervisor(self.directory, self.lock_fd, FakeApplication(),
            runtime.Settings("not-a-live-dsn", None, True, ("text", "memory")), {}, spawn=spawn)
        self.thread = threading.Thread(target=self.supervisor.serve,
            args=(self.app_server, self.ctrl_server), daemon=True)
        self.thread.start()

    def snapshot(self):
        return WorkerSnapshot.model_validate(control(self.directory, "status")["worker_control"])

    def change(self, role, action):
        state = self.snapshot()
        return WorkerChange(role=role, action=action, expected_epoch=state.epoch,
                            expected_revision=row(state, role).revision)

    def close(self):
        try:
            self.supervisor.shutdown.set()
            self.thread.join(6)
            assert not self.thread.is_alive()
        finally:
            # Only handles created by this isolated test, never arbitrary PIDs.
            for children in self.children.values():
                for child in children:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=3)
            self.app_server.close()
            self.ctrl_server.close()
            os.close(self.lock_fd)


@pytest.fixture
def live(tmp_path):
    running = LiveSupervisor(tmp_path / "runtime")
    try:
        eventually(lambda: all(row(running.snapshot(), role).process_alive for role in ("text", "memory")))
        yield running
    finally:
        running.close()


def test_real_socket_and_owned_children_restart_disable_enable(live):
    facade = RuntimeController(live.directory, env=ENV)
    observed = facade.status()
    assert observed.worker_control is not None
    text = live.children["text"][0]
    original = live.children["memory"][0]
    change = live.change("memory", "restart")
    result = facade.execute_worker(change)
    assert result.outcome == "ACCEPTED"
    assert facade.execute_worker(change).outcome == "STALE"
    eventually(lambda: len(live.children["memory"]) == 2 and row(live.snapshot(), "memory").process_alive)
    assert original.poll() is not None and text.poll() is None
    replacement = live.children["memory"][1]
    result = worker_control(live.directory, live.change("memory", "disable"))
    assert result["outcome"] == "ACCEPTED"
    eventually(lambda: row(live.snapshot(), "memory").state == "DISABLED")
    assert replacement.poll() is not None and text.poll() is None
    assert worker_control(live.directory, live.change("procedure", "enable"))["outcome"] == "BLOCKED"
    assert not live.children["procedure"]
    change = live.change("memory", "enable")
    assert worker_control(live.directory, change)["outcome"] == "ACCEPTED"
    eventually(lambda: len(live.children["memory"]) == 3 and row(live.snapshot(), "memory").process_alive")
    assert text.poll() is None
    assert len(live.children["text"]) == 1
    assert control(live.directory, "status")["state"] == "RUNNING"
    with pytest.raises(BlockingIOError):
        runtime._lock(live.directory)


def test_control_rejects_malformed_and_unregistered_requests(live):
    before = live.change("memory", "disable")
    valid = before.model_dump(mode="json")
    for payload in (
        {"action": "worker-control", "change": {**valid, "role": "arbitrary"}},
        {"action": "worker-control", "change": {**valid, "pid": 123}},
        {"action": "worker-control", "change": valid, "confirmed": True},
        {"action": "worker-control", "change": None},
    ):
        with pytest.raises((OSError, LocalUnavailable)):
            exchange(live.directory, CONTROL_SOCKET, payload, timeout=1)
    assert live.change("memory", "disable") == before
    assert row(live.snapshot(), "memory").process_alive


def test_facade_does_not_retry_uncertain_worker_delivery(live, monkeypatch):
    from persona_agent import admin_runtime
    facade = RuntimeController(live.directory, env=ENV)
    sent = []

    def lost(directory, change, *, timeout):
        sent.append(change)
        raise TimeoutError("private transport detail")

    monkeypatch.setattr(admin_runtime, "worker_control", lost)
    change = live.change("memory", "restart")
    result = facade.execute_worker(change)
    assert result.outcome == "UNKNOWN" and sent == [change]
    assert "private transport detail" not in result.model_dump_json()
    assert result.runtime.worker_control is not None


def test_facade_serializes_with_runtime_actions_and_old_supervisor_fails_closed(live, monkeypatch):
    from persona_agent import admin_runtime
    facade = RuntimeController(live.directory, env=ENV)
    change = live.change("memory", "disable")

    def unexpected(*args, **kwargs):
        pytest.fail("worker control should not have been dispatched")

    monkeypatch.setattr(admin_runtime, "worker_control", unexpected)
    facade._actions.acquire()
    try:
        assert facade.execute_worker(change).outcome == "BUSY"
    finally:
        facade._actions.release()
    old_status = control(live.directory, "status")
    old_status.pop("worker_control")
    monkeypatch.setattr(admin_runtime, "control", lambda *args, **kwargs: old_status)
    assert facade.status().worker_control is None
    assert facade.execute_worker(change).outcome == "UNAVAILABLE"
    assert row(live.snapshot(), "memory").process_alive
