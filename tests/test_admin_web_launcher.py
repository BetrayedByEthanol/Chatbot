"""Real loopback HTTP launcher smoke against the existing supervisor transport."""
import io
import re
import socket
import threading
import time

import pytest

pytest.importorskip("psycopg")
import httpx
import uvicorn

from persona_agent import admin_web
from persona_agent.admin_runtime import RuntimeController
from test_p35_f6a_local_runtime import Running, FakeApplication

pytestmark = pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="Linux local IPC")
PREFIX = "/api/v1/admin"


class Terminal(io.StringIO):
    def isatty(self):
        return True


def test_launcher_connects_existing_runtime_and_shutdown_is_independent(tmp_path, monkeypatch):
    directory = tmp_path / "runtime"
    env = {"PERSONA_APPLICATION_DSN": "not-a-live-dsn", "PERSONA_MODEL_ROUTING": "registry",
           "PERSONA_LOCAL_WORKERS": "text"}
    controller = RuntimeController(directory, env=env)
    running = Running(directory, FakeApplication())
    root = tmp_path / "dist"
    root.mkdir()
    (root / "assets").mkdir()
    (root / "index.html").write_text("<html>Dashboard smoke</html>")
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    terminal = Terminal()
    servers = []
    errors = []
    actual = uvicorn.Server

    def capture(config):
        server = actual(config)
        servers.append(server)
        return server

    monkeypatch.setattr(uvicorn, "Server", capture)

    def serve():
        try:
            admin_web.launch(directory=directory, dashboard_dir=root, port=port,
                start_runtime=True, open_browser=False, env=env, terminal=terminal)
        except BaseException as exc:
            errors.append(type(exc).__name__)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        until = time.monotonic() + 10
        while time.monotonic() < until and thread.is_alive():
            if servers and servers[0].started:
                break
            time.sleep(.025)
        assert not errors and servers and servers[0].started
        output = terminal.getvalue()
        match = re.search(r"(?m)^[A-Za-z0-9_-]{43}$", output)
        assert match is not None, "launcher did not issue an operator credential"
        assert "Runtime start/connect: COMPLETED (RUNNING)" in output
        base = f"http://127.0.0.1:{port}"
        with httpx.Client(base_url=base, headers={"Origin": base}, trust_env=False, timeout=5) as client:
            assert client.get("/").status_code == 200
            assert client.get(PREFIX + "/runtime/status").status_code == 401
            result = client.post(PREFIX + "/session", json={"kind": "operator", "credential": match.group(0)})
            assert result.status_code == 200
            assert match.group(0) not in result.text
            assert client.get(PREFIX + "/runtime/status").json()["state"] == "RUNNING"
            assert client.post(PREFIX + "/runtime/action", json={"action": "start", "confirmed": True}).json()["outcome"] == "COMPLETED"
            assert client.post(PREFIX + "/logout", json={}).status_code == 204
        assert running.child.terminated == 0
    finally:
        if servers:
            servers[0].should_exit = True
        thread.join(timeout=10)
        try:
            assert not thread.is_alive() and not errors
            assert controller.status().state == "RUNNING"
            assert running.child.terminated == 0
        finally:
            running.close()
    assert controller.status().state == "STOPPED"


def test_launcher_rejects_noninteractive_credential_output(tmp_path):
    from persona_agent.local_transport import LocalUnavailable
    with pytest.raises(LocalUnavailable):
        admin_web.launch(directory=tmp_path / "runtime", dashboard_dir=tmp_path,
            port=8765, start_runtime=False, open_browser=False, env={}, terminal=io.StringIO())
