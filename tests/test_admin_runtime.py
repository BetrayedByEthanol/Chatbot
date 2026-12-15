"""ADM-A5/B1–B4: facade against existing Linux supervisor and bounded CLI."""
import os
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from persona_agent import admin_runtime as admin
from persona_agent.local_runtime import _lock, _listen
from persona_agent.local_transport import CONTROL_SOCKET, runtime_directory
from test_p35_f6a_local_runtime import Running, FakeApplication

pytestmark = pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="Linux local IPC")
ENV = {"PERSONA_APPLICATION_DSN": "secret-dsn", "PERSONA_MODEL_ROUTING": "registry",
       "PERSONA_LOCAL_WORKERS": "text", "PERSONA_APPLICATION_TOKEN": "secret-bearer"}
READY = {"database": "REACHABLE", "schema": "FEATURE_SENTINELS_PRESENT",
         "provider": "REGISTRY_OWNER_PROBE_REQUIRED", "restore_startup": "PREACTIVATION_READY",
         "restore_blockers": []}


def controller(tmp_path, env=ENV):
    return admin.RuntimeController(tmp_path / "runtime", env=env)


def test_absent_stale_locked_and_unsafe_control_states(tmp_path):
    facade = controller(tmp_path)
    stopped = facade.status()
    assert (stopped.state, stopped.control_socket, stopped.owner_lock) == ("STOPPED", "ABSENT", "FREE")
    fd = _lock(facade.directory)
    try:
        held = facade.status()
        assert held.state == "UNAVAILABLE" and held.owner_lock == "HELD"
        assert facade.execute("start").outcome == "BLOCKED"
    finally:
        os.close(fd)
    listener = _listen(facade.directory, CONTROL_SOCKET)
    listener.close()
    assert facade.status().control_socket == "STALE"
    assert facade.status().state == "STOPPED"
    endpoint = facade.directory / CONTROL_SOCKET
    endpoint.unlink()
    endpoint.write_text("do not remove")
    assert facade.status().control_socket == "UNSAFE"
    assert facade.execute("start").outcome == "BLOCKED"
    assert endpoint.read_text() == "do not remove"


def test_reuse_live_supervisor_without_duplicate_start_or_client_stop(tmp_path, monkeypatch):
    facade = controller(tmp_path)
    running = Running(facade.directory, FakeApplication())
    try:
        def no_spawn(*args, **kwargs):
            pytest.fail("already running must not spawn another supervisor")
        monkeypatch.setattr(admin.subprocess, "run", no_spawn)
        state = facade.status()
        assert state.state == "RUNNING" and state.application == "LISTENING"
        assert state.control_socket == "REACHABLE" and state.owner_lock == "HELD"
        assert state.workers == {"text": "PROCESS_ALIVE"}
        assert facade.execute("start").outcome == "COMPLETED"
        assert admin.RuntimeController(facade.directory, env={}).execute("start").outcome == "COMPLETED"
        assert running.child.terminated == 0
        assert "secret" not in state.model_dump_json()
    finally:
        running.close()


def test_fixed_cli_actions_no_force_secret_or_automatic_retry(tmp_path, monkeypatch):
    facade = controller(tmp_path)
    states = ["STOPPED", "RUNNING", "RUNNING", "STOPPED"]
    calls = []

    def status():
        state = states.pop(0)
        return admin.RuntimeView(state=state, configuration="VALID",
            application="NOT_RUNNING" if state == "STOPPED" else "LISTENING",
            control_socket="ABSENT" if state == "STOPPED" else "REACHABLE",
            owner_lock="FREE" if state == "STOPPED" else "HELD")

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(facade, "status", status)
    monkeypatch.setattr(admin.subprocess, "run", run)
    assert facade.execute("start").outcome == "COMPLETED"
    assert facade.execute("stop").outcome == "COMPLETED"
    assert [args[-1] for args, _ in calls] == ["start", "stop"]
    for args, kwargs in calls:
        assert args[:-1] == [sys.executable, "-m", "persona_agent.local_runtime",
                             "--runtime-dir", str(facade.directory)]
        assert kwargs["timeout"] == admin.ACTION_TIMEOUT
        assert "PERSONA_APPLICATION_TOKEN" not in kwargs["env"]
        assert "--force" not in args and "secret" not in repr(args)
    with pytest.raises(ValueError):
        facade.execute("force-stop")


def test_restart_preflight_busy_and_uncertain_timeout(tmp_path, monkeypatch):
    facade = controller(tmp_path)
    running = admin.RuntimeView(state="RUNNING", application="LISTENING", configuration="VALID",
        control_socket="REACHABLE", owner_lock="HELD")
    monkeypatch.setattr(facade, "status", lambda: running)
    monkeypatch.setattr(admin, "check_dependencies", lambda settings, **kwargs: {**READY, "provider": "UNAVAILABLE"})
    calls = []

    def timeout(args, **kwargs):
        calls.append(args)
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(admin.subprocess, "run", timeout)
    assert facade.execute("restart").outcome == "BLOCKED"
    assert calls == []
    monkeypatch.setattr(admin, "check_dependencies", lambda settings, **kwargs: READY)
    assert facade.execute("restart").outcome == "UNKNOWN"
    assert len(calls) == 1 and calls[0][-1] == "restart"
    facade._actions.acquire()
    try:
        assert facade.execute("stop").outcome == "BUSY"
        assert len(calls) == 1
    finally:
        facade._actions.release()


def test_explicit_health_sanitizes_and_does_not_infer(tmp_path, monkeypatch):
    facade = controller(tmp_path)
    calls = []
    def probe(settings, *, env):
        calls.append(settings.workers)
        return {**READY, "missing_features": ["operations", "postgresql://secret"],
                "restore_blockers": ["secret provider error"], "raw": "secret"}
    monkeypatch.setattr(admin, "check_dependencies", probe)
    assert facade.status().state == "STOPPED" and not calls
    value = facade.health()
    assert value.inference_probe == "NOT_RUN"
    assert value.dependencies.missing_features == ["operations"]
    assert value.dependencies.restore_blockers == ["UNCLASSIFIED_BLOCKER"]
    assert "secret" not in value.model_dump_json()
    assert calls == [("text",)]


def test_invalid_config_does_not_prevent_dashboard_status(tmp_path, monkeypatch):
    facade = controller(tmp_path, env={})
    assert facade.status().configuration == "INVALID"
    assert facade.health().configuration == "INVALID"
    assert facade.execute("start").outcome == "BLOCKED"
