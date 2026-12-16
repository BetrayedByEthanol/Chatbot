"""ADM-6B runner contracts without Docker or actual providers."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import adm_behavioral_run as runner
import compare_persona_models as comparison
from persona_agent.admin_evaluation import EvaluationRequest


def request(**changes):
    return EvaluationRequest.model_validate(dict(
        request_id=uuid4(), suite="dialogue", models=["qwen2.5:7b"],
        mode="full", thinking="off", confirmed=True) | changes)


def test_compose_uses_fresh_local_project_and_no_production_env(monkeypatch):
    monkeypatch.setenv("PERSONA_E2E_ADMIN_DSN", "production")
    monkeypatch.setenv("DOCKER_HOST", "tcp://remote")
    monkeypatch.setenv("E2E_POSTGRES_PASSWORD", "production")
    first = runner.DisposablePostgres()
    second = runner.DisposablePostgres()
    assert first.project != second.project
    assert first.env["E2E_POSTGRES_PASSWORD"] != "production"
    assert first.env["E2E_POSTGRES_PASSWORD"] != second.env["E2E_POSTGRES_PASSWORD"]
    assert "PERSONA_E2E_ADMIN_DSN" not in first.env and "DOCKER_HOST" not in first.env
    assert first.command[:4] == ["docker", "--host", "unix:///var/run/docker.sock", "compose"]
    assert "/dev/null" in first.command and first.command[-1] == first.project
    calls = []
    def run(args, *, capture=False):
        calls.append(args)
        return SimpleNamespace(stdout="127.0.0.1:49152\n")
    monkeypatch.setattr(first, "run", run)
    from psycopg.conninfo import conninfo_to_dict
    config = conninfo_to_dict(first.start())
    assert config["host"] == "127.0.0.1" and config["port"] == "49152"
    assert config["password"] == first.env["E2E_POSTGRES_PASSWORD"]
    first.close()
    assert calls[-1] == ["down", "-v", "--remove-orphans"]
    monkeypatch.setattr(second, "run", lambda *a, **k: SimpleNamespace(stdout="0.0.0.0:5432"))
    with pytest.raises(RuntimeError):
        second.start()


def test_single_cancel_before_case_does_not_invoke_provider(tmp_path, monkeypatch):
    (tmp_path / "cancel").touch()
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: pytest.fail("no child launch"))
    result, safe = runner.single(request(), tmp_path, 99, {})
    assert safe and result.state == "CANCELLED"
    assert result.cases[0].evidence == "NOT_RUN"
    assert result.cases[0].contract_passed is None


def test_comparison_cancel_before_first_preserves_not_run_inventory(tmp_path, monkeypatch):
    marker = tmp_path / "cancel"
    marker.touch()
    output = tmp_path / "comparison"
    monkeypatch.setattr(comparison.subprocess, "run", lambda *a, **k: pytest.fail("no child launch"))
    code = comparison.compare(["--models", "one,two", "--mode", "both", "--direct",
        "--output-dir", str(output)], cancel_file=marker,
        child_env={"PERSONA_E2E_ADMIN_DSN": "isolated"})
    import json
    summary = json.loads((output / "summary.json").read_text())
    assert code == 1 and summary["cancelled"]
    assert len(summary["not_run_case_ids"]) == 4 and summary["results"] == []
    assert summary["quality_winner"] is None


def test_result_projection_never_exposes_raw_content():
    row = runner.projected("case_01", "one", "full", "VERIFIED", {
        "contract_passed": True, "behavioral_checks_passed": False,
        "error_count": 1, "median_response_ms": 0.0, "raw": "private",
        "failure_diagnostics": [{"message": "secret"}], "bundle": "/secret",
        "review_status": "NO_PACKET",
    })
    assert row.contract_passed is True and row.behavioral_checks_passed is False
    assert row.median_ms == 0 and row.p95_ms is None
    assert "secret" not in row.model_dump_json() and "private" not in row.model_dump_json()
