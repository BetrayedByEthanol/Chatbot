"""ADM-1A: HTTP to actual PostgreSQL owners, through the app-host transport seam."""
import json
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")

from fastapi.testclient import TestClient

from persona_agent import admin_http as api
from persona_agent.application_auth import revoke_application_session
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.inspection import revoke_inspection_session
from persona_agent.lifecycle import TrustedPlatformActor
from test_phase1_conversation import seed, call, FakeGateway
from test_mvp07a_application import provision
from test_p35_f2a_developer_cli import credential
from test_admin_http import BASE, PREFIX, login, rename, approval


def test_http_owner_contracts(dsn, monkeypatch):
    user, iid, other = seed(dsn, two=True)
    foreign_user, foreign_id = seed(dsn)
    inspection = credential(dsn, user, iid)
    foreign_inspection = credential(dsn, foreign_user, foreign_id)
    app_credential = provision(dsn, user, iid)
    foreign_app = provision(dsn, foreign_user, foreign_id)
    gateway = FakeGateway()
    owner = AuthenticatedTextApplication(dsn, gateway)
    operator = TrustedPlatformActor(user_id=user, source_id="test.operator")

    def exchange(directory, token, request, *, timeout):
        return owner.handle(json.dumps({"token": token, "request": request}).encode())

    # Use the real application host and real owner transactions, without
    # launching a supervisor. Unix-socket transport is covered separately.
    monkeypatch.setattr(api, "application_request", exchange)
    app = api.create_admin_api(dsn=dsn, directory="/unused", instance_id=iid)
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        path = PREFIX + "/instances/" + str(iid)
        assert login(client, "inspection", foreign_inspection.token).status_code == 403
        assert login(client, "inspection", inspection.token).status_code == 200
        assert client.get(path).json()["version"] == 0
        assert client.get(PREFIX + "/instances/" + str(other)).status_code == 403
        assert client.post(PREFIX + "/rename/preview", json=rename(iid, 0)).status_code == 403
        call(dsn, revoke_inspection_session, operator, inspection.session_id)
        assert client.get(path).status_code == 403
        assert login(client, "application", foreign_app.token).status_code == 403
        assert login(client, "application", app_credential.token).status_code == 200
        assert client.post(PREFIX + "/rename/preview", json=rename(other, 0)).status_code == 403
        draft = rename(iid, 0)
        response = client.post(PREFIX + "/rename/preview", json=draft)
        assert response.status_code == 200, response.text
        assert response.json()["expected_version_matches"] is True
        args = approval(response.json())
        response = client.post(PREFIX + "/rename/approve", json={**args, "confirmed": True})
        assert response.status_code == 200, response.text
        receipt = response.json()
        assert receipt["result_version"] == 1
        assert receipt["execution_authorized"] is False
        assert client.post(PREFIX + "/rename/receipt", json=args).json()["event_id"] == receipt["event_id"]
        assert client.post(PREFIX + "/rename/approve", json={**args, "confirmed": True}).json()["replayed"]
        stale = client.post(PREFIX + "/rename/preview", json=rename(iid, 0))
        assert stale.status_code == 200 and stale.json()["expected_version_matches"] is False
        assert client.post(PREFIX + "/rename/approve",
                           json={**approval(stale.json()), "confirmed": True}).status_code == 409
        call(dsn, revoke_application_session, operator, app_credential.session_id)
        assert client.post(PREFIX + "/rename/receipt", json=args).status_code == 403

    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute("SELECT label,version FROM persona_instances WHERE id=%s",
                            (iid,)).fetchone() == ("New", 1)
        assert conn.execute("SELECT count(*) FROM events JOIN outbox USING(event_id) WHERE event_id=%s",
                            (receipt["event_id"],)).fetchone() == (1,)
    assert not gateway.calls
