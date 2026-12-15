"""ADM-1C HTTP boundary; real supervisor socket and PostgreSQL owner integration."""
import hashlib
import socket
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")

from fastapi.testclient import TestClient
from persona_agent import admin_http
from persona_agent.admin_runtime import RuntimeController
from persona_agent.application_host import AuthenticatedTextApplication
from test_admin_http import BASE, PREFIX, approval, login
from test_phase1_conversation import seed, FakeGateway
from test_mvp07a_application import provision, invoke
from test_p35_f2a_developer_cli import credential
from test_p35_f6a_local_runtime import Running
from test_p35_f1_inspection import snapshot

pytestmark = pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="Linux local IPC")
OPERATOR = "o" * 43
DIGEST = hashlib.sha256(OPERATOR.encode()).digest()


def test_runtime_operator_available_without_database_or_selected_persona(tmp_path):
    controller = RuntimeController(tmp_path / "runtime", env={})
    app = admin_http.create_admin_api(dsn="", directory=controller.directory,
        instance_id=None, runtime_controller=controller, operator_digest=DIGEST)
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        status = PREFIX + "/runtime/status"
        action = PREFIX + "/runtime/action"
        assert client.get(status).status_code == 401
        assert login(client, "operator", "x" * 43).status_code == 403
        response = login(client, "operator", OPERATOR)
        assert response.status_code == 200 and response.json()["instance_id"] is None
        assert OPERATOR not in response.text + response.headers["set-cookie"]
        assert client.get(PREFIX + "/session").json() == {"kind": "operator", "instance_id": None}
        assert client.get(status).json()["state"] == "STOPPED"
        assert client.get(PREFIX + "/runtime/health").json()["configuration"] == "INVALID"
        assert client.get(PREFIX + "/instances/" + str(uuid4())).status_code == 403
        assert client.post(PREFIX + "/lifecycle/list", json={}).status_code == 403
        assert client.post(action, json={"action": "start", "confirmed": False}).status_code == 403
        assert client.post(action, json={"action": "force-stop", "confirmed": True}).status_code == 422
        assert client.post(action, json={"action": "start", "confirmed": True, "pid": 42}).status_code == 422
        assert client.post(action, json={"action": "start", "confirmed": 1}).status_code == 422
        assert client.post(action, json={"action": "start", "confirmed": True},
                           headers={"Origin": "http://evil.test"}).status_code == 403
        result = client.post(action, json={"action": "start", "confirmed": True})
        assert result.status_code == 200 and result.json()["outcome"] == "BLOCKED"
        assert client.post(PREFIX + "/logout", json={}).status_code == 204
        assert client.get(status).status_code == 401


def prepare(client, state, action, target=None):
    change = {"action": action, "target_instance_id": str(target or state["instance_id"]),
        "expected_generation": state["generation"], "expected_presence_revision": state["presence_revision"],
        "expected_mode": state["mode"], "target_conversation_id": None}
    return client.post(PREFIX + "/lifecycle/preview", json={"request_id": str(uuid4()), "change": change})


def read_state(client):
    response = client.post(PREFIX + "/lifecycle/list", json={})
    assert response.status_code == 200, response.text
    return response.json()


def commit(client, preview):
    return client.post(PREFIX + "/lifecycle/approve", json={**approval(preview), "confirmed": True})


def test_lifecycle_http_real_owner_depart_return_switch_and_stale_scope(dsn, tmp_path):
    uid, first, second = seed(dsn, two=True)
    foreign_uid, foreign_id = seed(dsn)
    source = provision(dsn, uid, first)
    foreign = provision(dsn, foreign_uid, foreign_id)
    inspector = credential(dsn, uid, first)
    controller = RuntimeController(tmp_path / "runtime",
        env={"PERSONA_APPLICATION_DSN": dsn, "PERSONA_MODEL_ROUTING": "registry",
             "PERSONA_LOCAL_WORKERS": "text"})
    gateway = FakeGateway()
    owner = AuthenticatedTextApplication(dsn, gateway)
    running = Running(controller.directory, owner)
    try:
        before = snapshot(dsn, uid)
        app = admin_http.create_admin_api(dsn=dsn, directory=controller.directory,
            instance_id=first, runtime_controller=controller, operator_digest=DIGEST)
        with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
            workers = controller.status().worker_control
            text = next(row for row in workers.workers if row.role == "text")
            worker_command = {"role": "text", "action": "disable", "confirmed": True,
                "expected_epoch": str(workers.epoch), "expected_revision": text.revision}
            worker_path = PREFIX + "/runtime/workers/action"
            assert login(client, "application", source.token).status_code == 200
            assert client.post(worker_path, json=worker_command).status_code == 403
            assert login(client, "inspection", inspector.token).status_code == 200
            assert client.post(worker_path, json=worker_command).status_code == 403
            assert client.get(PREFIX + "/runtime/status").status_code == 403
            assert client.post(PREFIX + "/lifecycle/list", json={}).status_code == 403
            assert snapshot(dsn, uid) == before
            assert login(client, "lifecycle", foreign.token).status_code == 403
            assert login(client, "lifecycle", source.token).status_code == 200
            assert client.post(worker_path, json=worker_command).status_code == 403
            state = read_state(client)
            assert state["mode"] == "FOREGROUND" and state["generation"] == 1
            assert {r["instance_id"] for r in state["records"]} == {str(first), str(second)}
            assert client.get(PREFIX + "/runtime/status").status_code == 403
            assert prepare(client, state, "SWITCH", foreign_id).status_code == 403
            stale = prepare(client, state, "DEPART").json()
            assert invoke(owner, source, "presence", idempotency_key="adm1c-activity")["type"] == "presence"
            assert commit(client, stale).status_code == 409
            state = read_state(client)
            departure = prepare(client, state, "DEPART")
            assert departure.status_code == 200, departure.text
            p = departure.json()
            assert client.post(PREFIX + "/lifecycle/approve",
                json={**approval(p), "confirmed": False}).status_code == 403
            assert client.post(PREFIX + "/lifecycle/approve",
                json={**approval(p), "approval_sha256": "0"*64, "confirmed": True}).status_code == 403
            departed = commit(client, p)
            assert departed.status_code == 200, departed.text
            assert departed.json()["receipt"]["mode"] == "BACKGROUND"
            assert client.post(PREFIX + "/lifecycle/receipt", json=approval(p)).json()["status"] == "COMMITTED"
            # Same browser/application authority can reconnect in Background.
            assert client.get(PREFIX + "/session").status_code == 200
            state = read_state(client)
            assert state["mode"] == "BACKGROUND"
            p2 = prepare(client, state, "RETURN").json()
            returned = commit(client, p2)
            assert returned.status_code == 200, returned.text
            assert returned.json()["receipt"]["mode"] == "FOREGROUND"
            state = read_state(client)
            p3 = prepare(client, state, "SWITCH", second).json()
            result = commit(client, p3)
            assert result.status_code == 200, result.text
            value = result.json()
            assert value["successor_adopted"] is True
            assert value["receipt"]["generation"] == 2 and value["session_instance_id"] == str(second)
            assert "successor_credential" not in result.text and source.token not in result.text
            assert client.get(PREFIX + "/session").json()["instance_id"] == str(second)
            assert read_state(client)["instance_id"] == str(second)
            assert commit(client, p3).status_code == 403
            assert invoke(owner, source, "lifecycle_list")["code"] == "NOT_AUTHORIZED"
            p4 = prepare(client, read_state(client), "SWITCH", first).json()
            back = commit(client, p4)
            assert back.status_code == 200 and back.json()["receipt"]["generation"] == 3
            assert client.post(PREFIX + "/logout", json={}).status_code == 204
        # Closing/reopening browser/adapter neither kills nor deselects runtime.
        assert controller.status().state == "RUNNING"
        assert running.child.terminated == 0 and not gateway.calls
        import psycopg
        with psycopg.connect(dsn, autocommit=True) as conn:
            assert conn.execute("SELECT instance_id,generation,mode FROM persona_selection WHERE user_id=%s",
                                (uid,)).fetchone() == (first, 3, "FOREGROUND")
            assert conn.execute("SELECT count(*) FROM events JOIN outbox USING(event_id) WHERE event_id=%s",
                                (value["receipt"]["event_id"],)).fetchone() == (1,)
    finally:
        running.close()


def test_successor_adoption_never_revives_logged_out_session():
    sessions = admin_http._Sessions()
    first, second = uuid4(), uuid4()
    token = sessions.create("lifecycle", "a" * 43, None, first)
    original = sessions.get(token)
    sessions.remove(token)
    assert not sessions.adopt_successor(token, original, "b" * 43, second)
    token = sessions.create("lifecycle", "a" * 43, None, first)
    original = sessions.get(token)
    assert sessions.adopt_successor(token, original, "b" * 43, second)
    current = sessions.get(token)
    assert current.instance_id == second and current.expires == original.expires
    assert current.nonce != original.nonce
    assert not sessions.adopt_successor(token, original, "c" * 43, first)
