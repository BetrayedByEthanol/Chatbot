"""ADM-A1/A3 HTTP contract tests. Owner integration is tested independently."""
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")

from fastapi.testclient import TestClient

from persona_agent import admin_http as api
from persona_agent.inspection import InstanceMetadata
from persona_agent.runtime import PermissionDenied

BASE = "http://127.0.0.1:8765"
PREFIX = api.PREFIX
INSPECTION = "ins_" + "i" * 43
APPLICATION = "a" * 43
FOREIGN = "b" * 43
DIGEST = "d" * 64


@pytest.fixture
def boundary(monkeypatch):
    instance_id, user_id, persona_id = uuid4(), uuid4(), uuid4()
    state = SimpleNamespace(inspection_live=True, application_live=True,
                            version=1, label="Old", calls=[], previews={}, receipts={})
    identity = SimpleNamespace(instance_id=instance_id, user_id=user_id)

    @contextmanager
    def connect(dsn):
        yield object()

    def inspection_access(conn, token, target, action):
        assert action == api.InspectionAction.READ_METADATA
        if token != INSPECTION or not state.inspection_live or target != instance_id:
            raise PermissionDenied("private diagnostic detail")
        return identity

    def inspect(conn, token, target):
        inspection_access(conn, token, target, api.InspectionAction.READ_METADATA)
        return InstanceMetadata(instance_id=instance_id, user_id=user_id,
            persona_id=persona_id, version=state.version, mode="FOREGROUND",
            generation=2, background_epoch=0, presence_revision=1)

    def app_auth(conn, token):
        if token == FOREIGN:
            return SimpleNamespace(instance_id=uuid4(), user_id=uuid4())
        if token != APPLICATION or not state.application_live:
            raise PermissionDenied("private diagnostic detail")
        return identity

    def send(directory, token, body, *, timeout):
        assert token == APPLICATION
        state.calls.append(body.copy())
        rid = body["request_id"]
        action = body["action"]
        if not state.application_live:
            return {"type": "error", "code": "NOT_AUTHORIZED"}
        if action == "operational_admin_preview":
            assert body["change"]["action"] == "RENAME_PERSONA"
            if rid in state.receipts:
                return {**state.receipts[rid], "replayed": True}
            state.previews[rid] = body["change"]
            return {"type": "operational_admin_preview", "request_id": rid,
                "instance_id": str(instance_id), "generation": 2, "change": body["change"],
                "target": {"target_id": str(instance_id), "label": state.label,
                           "version": state.version, "status": "CONFIGURED"},
                "approval_sha256": DIGEST, "expires_at": "2099-01-01T00:00:00Z",
                "status": "PENDING", "expected_version_matches":
                    body["change"]["expected_version"] == state.version,
                "owner_validation": "PENDING_APPROVAL", "execution_authorized": False,
                "semantics": "LABEL_ONLY; stable identity, role and selection unchanged"}
        if rid not in state.previews:
            return {"type": "error", "code": "NOT_AUTHORIZED"}
        if action == "operational_admin_receipt":
            return state.receipts.get(rid, {"type": "operational_admin_receipt",
                "request_id": rid, "status": "PENDING", "execution_authorized": False})
        assert action == "operational_admin_approve"
        assert body["approval_sha256"] == DIGEST
        if rid in state.receipts:
            return {**state.receipts[rid], "replayed": True}
        change = state.previews[rid]
        if change["expected_version"] != state.version:
            return {"type": "error", "code": "CONFLICT"}
        state.version += 1
        state.label = change["new_label"]
        result = {"type": "operational_admin_receipt", "request_id": rid,
            "action": "RENAME_PERSONA", "target_id": str(instance_id),
            "result_version": state.version, "result_status": "CONFIGURED",
            "current_version": state.version, "current_status": "CONFIGURED",
            "event_id": str(uuid4()), "approved_at": "2026-01-01T00:00:00Z",
            "approval_source": "AUTHENTICATED_APPLICATION", "replayed": False,
            "execution_authorized": False, "operation_stop_confirmed": False}
        state.receipts[rid] = result
        return result

    monkeypatch.setattr(api, "_connect", connect)
    monkeypatch.setattr(api, "check_inspection_access", inspection_access)
    monkeypatch.setattr(api, "inspect_instance", inspect)
    monkeypatch.setattr(api, "authenticate_application", app_auth)
    monkeypatch.setattr(api, "application_request", send)
    app = api.create_admin_api(dsn="not-a-real-dsn", directory="/unused",
                              instance_id=instance_id)
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        yield client, state, instance_id


def login(client, kind, credential):
    return client.post(PREFIX + "/session", json={"kind": kind, "credential": credential})


def rename(instance_id, version=1):
    return {"request_id": str(uuid4()), "change": {"action": "RENAME_PERSONA",
        "target_id": str(instance_id), "expected_version": version, "new_label": "New"}}


def approval(preview):
    return {k: preview[k] for k in ("request_id", "approval_sha256", "preview_binding")}


def test_read_is_scoped_live_and_not_execution_authority(boundary):
    client, state, iid = boundary
    path = PREFIX + "/instances/" + str(iid)
    assert client.get(path).status_code == 401
    assert login(client, "inspection", APPLICATION).status_code == 403
    response = login(client, "inspection", INSPECTION)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert "Max-Age" not in cookie and INSPECTION not in cookie + response.text
    result = client.get(path)
    assert result.status_code == 200
    assert result.json()["instance_id"] == str(iid)
    assert result.headers["cache-control"] == "no-store"
    assert client.get(PREFIX + "/instances/" + str(uuid4())).status_code == 403
    assert client.post(PREFIX + "/rename/preview", json=rename(iid)).status_code == 403
    assert not state.calls
    state.inspection_live = False
    result = client.get(path)
    assert result.status_code == 403
    assert "private diagnostic detail" not in result.text


def test_exact_preview_approval_receipt_and_replay(boundary):
    client, state, iid = boundary
    assert login(client, "application", APPLICATION).status_code == 200
    assert client.get(PREFIX + "/instances/" + str(iid)).status_code == 403
    preview = client.post(PREFIX + "/rename/preview", json=rename(iid))
    assert preview.status_code == 200, preview.text
    assert state.version == 1
    data = approval(preview.json())
    assert client.post(PREFIX + "/rename/receipt", json=data).json()["status"] == "PENDING"
    assert client.post(PREFIX + "/rename/approve", json={**data, "confirmed": False}).status_code == 403
    assert client.post(PREFIX + "/rename/approve", json={**data, "confirmed": 1}).status_code == 422
    for changes in ({"approval_sha256": "e"*64}, {"request_id": str(uuid4())},
                    {"preview_binding": "f"*64}):
        assert client.post(PREFIX + "/rename/approve",
                           json={**data, **changes, "confirmed": True}).status_code == 403
    assert state.version == 1
    result = client.post(PREFIX + "/rename/approve", json={**data, "confirmed": True})
    assert result.status_code == 200, result.text
    assert result.json()["result_version"] == 2
    assert result.json()["execution_authorized"] is False
    assert state.label == "New"
    replay = client.post(PREFIX + "/rename/approve", json={**data, "confirmed": True})
    assert replay.json()["replayed"] is True and state.version == 2
    assert client.post(PREFIX + "/rename/receipt", json=data).json()["event_id"] == result.json()["event_id"]


def test_stale_foreign_revoked_and_session_binding(boundary):
    client, state, iid = boundary
    assert login(client, "application", FOREIGN).status_code == 403
    assert login(client, "application", APPLICATION).status_code == 200
    assert client.post(PREFIX + "/rename/preview", json=rename(uuid4())).status_code == 403
    assert not state.calls
    data = approval(client.post(PREFIX + "/rename/preview", json=rename(iid)).json())
    state.version = 2
    assert client.post(PREFIX + "/rename/approve", json={**data, "confirmed": True}).status_code == 409
    assert state.label == "Old"
    state.application_live = False
    before = len(state.calls)
    assert client.post(PREFIX + "/rename/receipt", json=data).status_code == 403
    assert client.post(PREFIX + "/rename/approve", json={**data, "confirmed": True}).status_code == 403
    assert len(state.calls) == before
    state.application_live = True
    assert login(client, "application", APPLICATION).status_code == 200
    assert client.post(PREFIX + "/rename/approve", json={**data, "confirmed": True}).status_code == 403


def test_expiration_logout_csrf_and_validation(boundary, monkeypatch):
    client, state, iid = boundary
    monkeypatch.setattr(api, "monotonic", lambda: 10.0)
    assert login(client, "inspection", INSPECTION).status_code == 200
    path = PREFIX + "/instances/" + str(iid)
    assert client.get(path, headers={"Host": "attacker.test"}).status_code == 403
    assert client.post(PREFIX + "/logout", json={}, headers={"Origin": "http://evil.test"}).status_code == 403
    assert client.get(path).status_code == 200
    monkeypatch.setattr(api, "monotonic", lambda: 10.0 + api.SESSION_SECONDS)
    assert client.get(path).status_code == 401
    assert login(client, "application", APPLICATION).status_code == 200
    bad = client.post(PREFIX + "/rename/preview", json={**rename(iid), "actor": "spoof"})
    assert bad.status_code == 422
    wrong = rename(iid)
    wrong["change"]["action"] = "CANCEL_OPERATION"
    assert client.post(PREFIX + "/rename/preview", json=wrong).status_code == 422
    malformed = client.post(PREFIX + "/session", json={"kind": "bad", "credential": APPLICATION})
    assert malformed.status_code == 422 and APPLICATION not in malformed.text
    assert client.post(PREFIX + "/session", json={"kind": "application", "credential": "x"*17000}).status_code == 413
    assert client.post(PREFIX + "/logout", json={}).status_code == 204
    assert client.post(PREFIX + "/rename/preview", json=rename(iid)).status_code == 401
    assert not state.calls
