"""Operator-only HTTP controls delegate to the actual same-UID supervisor."""
import hashlib
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")

from fastapi.testclient import TestClient
from persona_agent.admin_http import create_admin_api
from persona_agent.admin_runtime import RuntimeController
from test_admin_worker_control import live, ENV, row, eventually

BASE = "http://127.0.0.1:8765"
PREFIX = "/api/v1/admin"
ACTION = PREFIX + "/runtime/workers/action"
STATUS = PREFIX + "/runtime/status"
OPERATOR = "o" * 43


def payload(live, role, action, **changes):
    return {**live.change(role, action).model_dump(mode="json"), "confirmed": True, **changes}


def test_http_operator_confirmation_scope_and_no_replay(live):
    facade = RuntimeController(live.directory, env=ENV)
    app = create_admin_api(dsn="", directory=live.directory, instance_id=None,
        runtime_controller=facade, operator_digest=hashlib.sha256(OPERATOR.encode()).digest())
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        body = payload(live, "memory", "disable")
        assert client.post(ACTION, json=body).status_code == 401
        assert client.post(PREFIX + "/session", json={"kind": "operator", "credential": OPERATOR}).status_code == 200
        observed = client.get(STATUS).json()
        assert observed["worker_control"]["epoch"] == body["expected_epoch"]
        assert client.post(ACTION, json={**body, "confirmed": False}).status_code == 403
        assert client.post(ACTION, json={**body, "confirmed": 1}).status_code == 422
        assert client.post(ACTION, json={**body, "role": "unregistered"}).status_code == 422
        assert client.post(ACTION, json={**body, "pid": 42}).status_code == 422
        assert client.post(ACTION, json={**body, "action": "kill"}).status_code == 422
        assert client.post(ACTION, json=body, headers={"Origin": "http://other.test"}).status_code == 403
        assert client.post(ACTION, json={**body, "expected_epoch": str(uuid4())}).json()["outcome"] == "STALE"
        assert client.post(ACTION, json=payload(live, "procedure", "enable")).json()["outcome"] == "BLOCKED"
        assert row(live.snapshot(), "memory").process_alive
        result = client.post(ACTION, json=body)
        assert result.status_code == 200, result.text
        assert result.json()["outcome"] == "ACCEPTED"
        assert result.json()["action"] == "disable" and result.json()["role"] == "memory"
        assert client.post(ACTION, json=body).json()["outcome"] == "STALE"
        eventually(lambda: row(live.snapshot(), "memory").state == "DISABLED")
        assert row(live.snapshot(), "text").process_alive
        assert not live.children["procedure"]
        assert client.post(PREFIX + "/logout", json={}).status_code == 204
        assert client.post(ACTION, json=payload(live, "memory", "enable")).status_code == 401
    assert row(live.snapshot(), "memory").state == "DISABLED"
    assert row(live.snapshot(), "text").process_alive
