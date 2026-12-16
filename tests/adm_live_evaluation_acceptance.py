"""ADM-7 real offline evaluation: HTTP -> child -> Docker PostgreSQL/Ollama.

Run only as an explicit acceptance command on an isolated CI/test host.
No production DB or provider override, no raw evidence upload.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
from time import monotonic, sleep
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from persona_agent.admin_evaluation import EvaluationController, ROOT, SUITES
from persona_agent.admin_http import PREFIX, create_admin_api
from persona_agent.admin_runtime import RuntimeController
from persona_agent.local_runtime import _lock
from scripts.compare_persona_models import comparison_review_status

BASE = "http://127.0.0.1:8765"
RUNNING = {"RUNNING", "CANCEL_REQUESTED"}
PATH = PREFIX + "/evaluation"


def owned_names():
    result = set()
    for args in (["ps", "-a", "--format", "{{.Names}}"],
                 ["network", "ls", "--format", "{{.Name}}"],
                 ["volume", "ls", "--format", "{{.Name}}"]):
        raw = subprocess.check_output(["docker", "--host", "unix:///var/run/docker.sock",
                                      *args], text=True, timeout=20)
        result.update(name for name in raw.splitlines() if name.startswith("persona-adm-"))
    return result


def view(client):
    response = client.get(PATH + "/status")
    assert response.status_code == 200
    return response.json()


def wait_terminal(client, run_id, seconds=600):
    until = monotonic() + seconds
    while monotonic() < until:
        result = view(client)
        assert result["run_id"] == run_id
        if result["state"] not in RUNNING:
            return result
        sleep(1)
    raise AssertionError("offline evaluation did not publish a terminal state in the acceptance window")


def start(client, models, mode="model-only"):
    request = dict(request_id=str(uuid4()), suite="preference", models=models,
                   mode=mode, thinking="default", confirmed=True)
    response = client.post(PATH + "/start", json=request)
    assert response.status_code == 200
    result = response.json()
    assert result["run_id"] == request["request_id"] and result["state"] == "RUNNING"
    return request


def test_live_offline_comparison_and_cancel(tmp_path):
    assert os.environ.get("ADM_ACCEPTANCE_DISPOSABLE") == "1", (
        "explicit isolated host required; do not run against production"
    )
    models = os.environ["ADM_ACCEPTANCE_MODELS"].split(",")
    assert len(models) == 2 and len(set(models)) == 2
    before = owned_names()
    runtime = RuntimeController(tmp_path / "r", env={})
    controller = EvaluationController(runtime.directory)
    token = "o" * 43  # CI-only synthetic credential
    app = create_admin_api(dsn="", directory=runtime.directory, instance_id=None,
        runtime_controller=runtime, operator_digest=hashlib.sha256(token.encode()).digest(),
        evaluation_controller=controller)
    results = {}
    pending = None
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        assert client.get(PATH + "/status").status_code == 401
        assert client.post(PREFIX + "/session", json={"kind": "operator", "credential": token}).status_code == 200
        assert view(client)["state"] == "IDLE"
        try:
            comparison = start(client, models)
            pending = comparison["request_id"]
            # Exact duplicate must refer to the current run. Other jobs and
            # runtime startup are excluded by the existing inherited owner lock.
            replay = client.post(PATH + "/start", json=comparison)
            assert replay.status_code == 200 and replay.json()["run_id"] == pending
            with pytest.raises(BlockingIOError):
                _lock(runtime.directory)
            assert client.post(PATH + "/start", json={
                **comparison, "request_id": str(uuid4())}).status_code == 409
            blocked = client.post(PREFIX + "/runtime/action", json={"action": "start", "confirmed": True})
            assert blocked.status_code == 200 and blocked.json()["outcome"] == "BLOCKED"
            result = wait_terminal(client, pending)
            assert result["state"] == "COMPLETED" and result["reason"] == "NONE", (
                "actual comparison failed or evidence unconfirmed; inspect local private runner evidence"
            )
            expected_turns = sum(step["action"] == "message" for step in
                json.loads((ROOT / SUITES["preference"]).read_text())["steps"])
            assert len(result["cases"]) == 2 and {c["model"] for c in result["cases"]} == set(models)
            for case in result["cases"]:
                assert case["mode"] == "model-only" and case["evidence"] == "VERIFIED"
                assert case["contract_passed"] and case["behavioral_checks_passed"]
                assert case["delivered"] == case["timed"] == expected_turns
                assert case["median_ms"] is not None and case["p95_ms"] is not None
                assert case["review_status"] == "AWAITING_INDEPENDENT_HUMAN_REVIEW"
            job = ROOT / "artifacts" / "adm-evaluation" / pending
            assert job.stat().st_mode & 0o077 == 0
            directory = job / "comparison"
            status = comparison_review_status(directory)
            assert status["quality_winner"] is None and status["natural_quality_accepted"] is None
            assert {r["status"] for r in status["cases"]} == {"REVIEW_INCOMPLETE_OR_INVALID"}
            assert all((directory / f'{case["case_id"]}.review.json').is_file() for case in result["cases"])
            results["comparison"] = {"state": result["state"], "cases": result["cases"],
                                     "review_status_counts": status["status_counts"]}
            assert owned_names() == before, "comparison left its disposable Compose resources"
            fd = _lock(runtime.directory)
            os.close(fd)
            pending = None

            # Cancellation of a real child before/between model calls still
            # requires a terminal outcome, owner lock release and owned cleanup.
            cancelled = start(client, [models[0]], mode="full")
            pending = cancelled["request_id"]
            wrong = client.post(PATH + "/cancel", json={"run_id": str(uuid4()), "confirmed": True})
            assert wrong.status_code == 409
            response = client.post(PATH + "/cancel", json={"run_id": pending, "confirmed": True})
            assert response.status_code == 200 and response.json()["run_id"] == pending
            assert response.json()["state"] in {"CANCEL_REQUESTED", "CANCELLED"}
            final = wait_terminal(client, pending, seconds=240)
            assert final["state"] == "CANCELLED" and final["reason"] == "NONE"
            assert all(c["review_status"] != "AWAITING_INDEPENDENT_HUMAN_REVIEW" for c in final["cases"])
            assert owned_names() == before, "cancelled run left its disposable Compose resources"
            fd = _lock(runtime.directory)
            os.close(fd)
            results["cancel"] = {"state": final["state"], "case_count": len(final["cases"])}
            pending = None
        finally:
            # Never kill the provider, force-release the owner lock or delete a
            # retained project after uncertain publication. Request bounded
            # cooperative cleanup of only the exact active test.
            if pending is not None:
                try:
                    if view(client)["state"] in RUNNING:
                        client.post(PATH + "/cancel", json={"run_id": pending, "confirmed": True})
                        wait_terminal(client, pending, seconds=200)
                except (AssertionError, OSError):
                    pass

    # Only content-free numerical observations; never upload the private
    # directory, ZIPs, transcripts, model map, scorecards or runner logs.
    report = ROOT / "artifacts" / "adm7-live-summary.json"
    report.parent.mkdir(exist_ok=True)
    results["checkout_sha"] = subprocess.check_output(["git", "rev-parse", "HEAD"],
                                                       cwd=ROOT, text=True).strip()
    results["candidate_head"] = os.environ.get("ADM_CANDIDATE_HEAD")
    results["natural_quality_accepted"] = None
    with report.open("x", encoding="utf-8") as stream:
        json.dump(results, stream, indent=2)
        stream.write("\n")
