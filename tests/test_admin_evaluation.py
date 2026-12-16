"""ADM-6B: bounded offline workload, real runtime lock and HTTP authority."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")

from pydantic import ValidationError
from fastapi.testclient import TestClient
from persona_agent import admin_evaluation as evaluation
from persona_agent.admin_http import create_admin_api, PREFIX
from persona_agent.admin_runtime import RuntimeController
from persona_agent.local_runtime import _lock
from test_admin_http import BASE, login

pytestmark = pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="Linux local IPC")


def body(**overrides):
    return dict(request_id=str(uuid4()), suite="dialogue", models=["qwen2.5:7b"],
                mode="full", thinking="off", confirmed=True, **{}) | overrides


@pytest.mark.parametrize("changes", [
    {"models": []}, {"models": ["x", "x"]}, {"models": ["x;command"]},
    {"models": ["x/../../file"]}, {"models": ["--flag"]},
    {"models": [str(i) for i in range(6)]}, {"mode": "both"},
    {"suite": "../private"}, {"ollama_url": "https://remote.test"},
    {"confirmed": "true"}, {"models": [1]}, {"dsn": "private"},
])
def test_request_allowlist(changes):
    with pytest.raises(ValidationError):
        evaluation.EvaluationRequest.model_validate(body(**changes))


def test_child_environment_drops_production_credentials():
    env = evaluation.isolated_environment({
        "PATH": "/bin", "HOME": "/home/operator", "LANG": "C",
        "PERSONA_E2E_ADMIN_DSN": "production",
        "PERSONA_APPLICATION_DSN": "production", "OPENAI_API_KEY": "secret",
        "DOCKER_HOST": "tcp://remote", "PYTHONPATH": "untrusted",
        "E2E_POSTGRES_PASSWORD": "production",
    })
    assert env == {"PATH": "/bin", "HOME": "/home/operator", "LANG": "C"}


def test_managed_runtime_lock_blocks_launch(tmp_path, monkeypatch):
    controller = evaluation.EvaluationController(tmp_path / "runtime", root=tmp_path)
    fd = _lock(controller.directory)
    try:
        monkeypatch.setattr(evaluation.subprocess, "Popen",
                            lambda *a, **k: pytest.fail("must not spawn while lock held"))
        with pytest.raises(BlockingIOError):
            controller.start(evaluation.EvaluationRequest.model_validate(body()))
        assert not (tmp_path / "artifacts").exists()
    finally:
        os.close(fd)


def test_real_inherited_owner_lock_and_cooperative_cancel(tmp_path, monkeypatch):
    controller = evaluation.EvaluationController(tmp_path / "runtime", root=tmp_path,
        env={"PATH": os.environ.get("PATH", ""), "PERSONA_APPLICATION_DSN": "secret"})
    real_popen = subprocess.Popen
    children = []

    def spawn(argv, **kwargs):
        assert argv[0] == sys.executable and Path(argv[1]).name == "adm_behavioral_run.py"
        assert "PERSONA_APPLICATION_DSN" not in kwargs["env"]
        fd = kwargs["pass_fds"][0]
        job = Path(argv[3])
        # A real child inherits the open-file description and stays alive
        # until the exact cancellation marker is observed. No provider/DB.
        code = ("import os,sys,time,pathlib;"
                "os.fstat(int(sys.argv[1]));"
                "p=pathlib.Path(sys.argv[2]);"
                "\nwhile not (p/'cancel').exists(): time.sleep(.02)\n"
                "(p/'dashboard-result.json').write_text("
                "'{\"state\":\"CANCELLED\",\"cases\":[],\"reason\":\"NONE\"}')\n"
                "sys.exit(130)")
        child = real_popen([sys.executable, "-c", code, str(fd), str(job)], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(evaluation.subprocess, "Popen", spawn)
    request = evaluation.EvaluationRequest.model_validate(body())
    try:
        started = controller.start(request)
        assert started.state == "RUNNING"
        assert controller.start(request).run_id == started.run_id
        assert len(children) == 1
        with pytest.raises(ValueError):
            controller.start(request.model_copy(update={"suite": "preference"}))
        with pytest.raises(BlockingIOError):
            controller.start(evaluation.EvaluationRequest.model_validate(body()))
        with pytest.raises(BlockingIOError):
            _lock(controller.directory)
        with pytest.raises(ValueError):
            controller.cancel(evaluation.CancelRequest(run_id=uuid4(), confirmed=True))
        assert not (controller._job / "cancel").exists()
        with pytest.raises(PermissionError):
            controller.cancel(evaluation.CancelRequest(run_id=request.request_id, confirmed=False))
        controller.cancel(evaluation.CancelRequest(run_id=request.request_id, confirmed=True))
        assert (controller._job / "cancel").is_file()
        children[0].wait(timeout=10)
        assert controller.status().state == "CANCELLED"
        fd = _lock(controller.directory)
        os.close(fd)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


def test_process_result_mismatch_is_unknown(tmp_path):
    controller = evaluation.EvaluationController(tmp_path / "runtime", root=tmp_path)
    request = evaluation.EvaluationRequest.model_validate(body())
    controller._request = request
    controller._job = tmp_path
    class Process:
        def poll(self):
            return 0
    controller._process = Process()
    assert controller.status().state == "UNKNOWN"
    (tmp_path / "dashboard-result.json").write_text(json.dumps({"state": "FAILED"}))
    assert controller.status().state == "UNKNOWN"


def test_operator_http_disabled_confirmation_and_busy(tmp_path):
    facade = RuntimeController(tmp_path / "runtime", env={})
    token = "o" * 43
    common = dict(dsn="not-a-real-dsn", directory=facade.directory, instance_id=None,
                  runtime_controller=facade, operator_digest=hashlib.sha256(token.encode()).digest())
    path = PREFIX + "/evaluation"
    with TestClient(create_admin_api(**common), base_url=BASE, headers={"Origin": BASE}) as client:
        assert client.get(path + "/status").status_code == 401
        assert login(client, "operator", token).status_code == 200
        assert client.get(path + "/status").json()["enabled"] is False
        assert client.post(path + "/start", json=body()).status_code == 409
    controller = evaluation.EvaluationController(facade.directory, root=tmp_path)
    with TestClient(create_admin_api(**common, evaluation_controller=controller),
                    base_url=BASE, headers={"Origin": BASE}) as client:
        assert client.post(path + "/start", json=body()).status_code == 401
        assert login(client, "operator", token).status_code == 200
        assert client.get(path + "/status").json()["state"] == "IDLE"
        assert client.post(path + "/start", json=body(confirmed=False)).status_code == 403
        assert client.post(path + "/start", json=body(models=["bad;id"])).status_code == 422
        assert client.post(path + "/start", json=body(),
                           headers={"Origin": "http://evil.test"}).status_code == 403
        fd = _lock(facade.directory)
        try:
            assert client.post(path + "/start", json=body()).status_code == 409
        finally:
            os.close(fd)
        assert client.post(path + "/cancel", json={"run_id": str(uuid4()),
                            "confirmed": True}).status_code == 409
        assert client.get(path + "/status").headers["cache-control"] == "no-store"
