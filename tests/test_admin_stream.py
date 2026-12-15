"""ADM-A2/A4/A3 stream boundary and real collected-diagnostic owner integration."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest

pytest.importorskip("psycopg")

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from persona_agent import admin_http, admin_stream
from persona_agent.diagnostic_collection import DiagnosticTailPage, collect_diagnostics
from persona_agent.diagnostics import (
    DiagnosticBuffer, DiagnosticCode, DiagnosticDomain, DiagnosticEvent,
    DiagnosticOutcome, DiagnosticReason, Severity,
)
from persona_agent.inspection import revoke_inspection_session
from test_admin_http import BASE, PREFIX, INSPECTION, APPLICATION, boundary, login
from test_phase1_conversation import seed, call
from test_p35_f1_inspection import operator
from test_p35_f2a_developer_cli import credential

WS = "ws://127.0.0.1:8765" + PREFIX + "/diagnostics/live"


def subscribe(ws, after="0"):
    ws.send_json({"type": "subscribe", "after": after})


def ack(ws, frame):
    ws.send_json({"type": "ack", "after": frame["next_after"]})


def close_code(ws, code):
    with pytest.raises(WebSocketDisconnect) as error:
        ws.receive_json()
    assert error.value.code == code


def test_stream_requires_cookie_origin_host_and_inspection_authority(boundary):
    client, state, iid = boundary
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(WS, headers={"Origin": BASE}):
            pytest.fail("anonymous stream accepted")
    assert login(client, "application", APPLICATION).status_code == 200
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(WS, headers={"Origin": BASE}):
            pytest.fail("application authority converted to inspection")
    assert login(client, "inspection", INSPECTION).status_code == 200
    for url, headers in ((WS, {"Origin": "http://evil.test"}),
                         (WS, {"Origin": BASE, "Host": "evil.test"}),
                         (WS + "?after=0", {"Origin": BASE})):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(url, headers=headers):
                pytest.fail("invalid WebSocket boundary accepted")


def test_bounded_stream_resume_ack_and_session_logout(boundary, monkeypatch):
    client, state, iid = boundary
    monkeypatch.setattr(admin_stream, "POLL_SECONDS", 0.01)
    calls = []

    def page(dsn, token, instance, after):
        assert token == INSPECTION and instance == iid
        calls.append(after)
        return DiagnosticTailPage((), after, after, False, 0, 0)

    monkeypatch.setattr(admin_stream, "_page", page)
    assert login(client, "inspection", INSPECTION).status_code == 200
    with client.websocket_connect(WS, headers={"Origin": BASE}) as ws:
        subscribe(ws, "9007199254740993")
        first = ws.receive_json()
        assert first["next_after"] == "9007199254740993"
        assert first["records"] == [] and calls == [9007199254740993]
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(WS, headers={"Origin": BASE}):
                pytest.fail("duplicate stream accepted")
        # No additional owner page is read until the first is acknowledged.
        assert calls == [9007199254740993]
        assert client.post(PREFIX + "/logout", json={}).status_code == 204
        ack(ws, first)
        close_code(ws, 4403)
    assert calls == [9007199254740993]


def test_stream_rejects_commands_malformed_cursor_and_slow_client(boundary, monkeypatch):
    client, state, iid = boundary
    monkeypatch.setattr(admin_stream, "ACK_SECONDS", 0.3)
    monkeypatch.setattr(admin_stream, "_page",
        lambda *args: DiagnosticTailPage((), 0, 0, False, 0, 0))
    assert login(client, "inspection", INSPECTION).status_code == 200
    for bad in ({"type": "command", "after": "0"},
                {"type": "subscribe", "after": 0},
                {"type": "subscribe", "after": "9223372036854775808"},
                {"type": "subscribe", "after": "0", "instance_id": str(uuid4())}):
        with client.websocket_connect(WS, headers={"Origin": BASE}) as ws:
            ws.send_json(bad)
            close_code(ws, 4400)
    with client.websocket_connect(WS, headers={"Origin": BASE}) as ws:
        subscribe(ws)
        assert ws.receive_json()["next_after"] == "0"
        close_code(ws, 4408)


def test_same_origin_dashboard_assets(tmp_path):
    iid = uuid4()
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html><script src='/assets/main.js'></script></html>")
    (tmp_path / "assets" / "main.js").write_text("console.log('test')")
    app = admin_http.create_admin_api(dsn="unused", directory="/unused", instance_id=iid,
                                      dashboard_dir=tmp_path)
    with TestClient(app, base_url=BASE) as client:
        response = client.get("/")
        assert response.status_code == 200 and "/assets/main.js" in response.text
        assert response.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert client.get("/assets/main.js").status_code == 200
        assert client.get("/assets/missing.js").status_code == 404
        assert client.get("/assets/../index.html").status_code == 404
        assert client.get("/", headers={"Host": "attacker.test"}).status_code == 403
    with TestClient(admin_http.create_admin_api(dsn="unused", directory="/unused",
                    instance_id=iid), base_url=BASE) as client:
        assert client.get("/").status_code == 503


def test_real_collected_stream_scope_gap_reconnect_and_revocation(dsn, monkeypatch):
    import psycopg
    monkeypatch.setattr(admin_stream, "POLL_SECONDS", 0.01)
    user, iid = seed(dsn)
    foreign, other = seed(dsn)
    token = credential(dsn, user, iid)
    foreign_token = credential(dsn, foreign, other)

    def collect(uid, instance, domain):
        buffer = DiagnosticBuffer()
        assert buffer.emit(DiagnosticEvent(uid, instance, uuid4(), Severity.INFO,
            domain, DiagnosticCode.DECISION, DiagnosticOutcome.SUCCESS, DiagnosticReason.COMPLETED))
        call(dsn, collect_diagnostics, operator(uid), instance, buffer)

    collect(user, iid, DiagnosticDomain.CONVERSATION)
    collect(foreign, other, DiagnosticDomain.TOOL)
    collect(user, iid, DiagnosticDomain.MODEL)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("""UPDATE collected_diagnostics SET recorded_at=clock_timestamp()-interval '20 minutes',
            expires_at=clock_timestamp()-interval '10 minutes'
            WHERE user_id=%s AND instance_id=%s AND collection_sequence=1""", (user, iid))
    app = admin_http.create_admin_api(dsn=dsn, directory="/unused", instance_id=iid)
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        assert login(client, "inspection", foreign_token.token).status_code == 403
        assert login(client, "inspection", token.token).status_code == 200
        with client.websocket_connect(WS, headers={"Origin": BASE}) as ws:
            subscribe(ws)
            page = ws.receive_json()
            assert page["instance_id"] == str(iid)
            assert page["next_after"] == page["high_watermark"] == "2"
            assert page["unavailable_collected"] == "1"
            assert [r["domain"] for r in page["records"]] == ["MODEL"]
            assert "user_id" not in page["records"][0] and "source_id" not in page["records"][0]
        # Resume at the last received page after disconnect; no duplicate.
        collect(user, iid, DiagnosticDomain.APPLICATION)
        with client.websocket_connect(WS, headers={"Origin": BASE}) as ws:
            subscribe(ws, page["next_after"])
            resumed = ws.receive_json()
            assert resumed["next_after"] == "3" and resumed["unavailable_collected"] == "0"
            assert [r["domain"] for r in resumed["records"]] == ["APPLICATION"]
            call(dsn, revoke_inspection_session, operator(user), token.session_id)
            ack(ws, resumed)
            close_code(ws, 4403)


def test_consent_bound_metadata_stream_closes_on_consent_withdrawal(dsn, monkeypatch):
    from persona_agent.application_contracts import InspectionContent
    from persona_agent.inspection_consent import revoke_inspection_consent
    from test_p35_f2b_private_diagnostics import private_token

    monkeypatch.setattr(admin_stream, "POLL_SECONDS", 0.01)
    user, iid = seed(dsn)
    _, _, grant, token = private_token(dsn, user, iid, InspectionContent.MEMORY)
    app = admin_http.create_admin_api(dsn=dsn, directory="/unused", instance_id=iid)
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        assert login(client, "inspection", token.token).status_code == 200
        with client.websocket_connect(WS, headers={"Origin": BASE}) as ws:
            subscribe(ws)
            page = ws.receive_json()
            assert page["records"] == []
            call(dsn, revoke_inspection_consent, operator(user), grant.grant_id)
            ack(ws, page)
            close_code(ws, 4403)


def test_stream_session_expiry_and_cursor_reset(boundary, monkeypatch):
    client, state, iid = boundary
    clock = [10.0]
    monkeypatch.setattr(admin_http, "monotonic", lambda: clock[0])
    monkeypatch.setattr(admin_stream, "POLL_SECONDS", 0.01)

    def page(dsn, token, instance, after):
        if after:
            raise ValueError("tail cursor exceeds scope watermark")
        return DiagnosticTailPage((), 0, 0, False, 0, 0)

    monkeypatch.setattr(admin_stream, "_page", page)
    assert login(client, "inspection", INSPECTION).status_code == 200
    with client.websocket_connect(WS, headers={"Origin": BASE}) as ws:
        subscribe(ws, "1")
        close_code(ws, 4409)
    with client.websocket_connect(WS, headers={"Origin": BASE}) as ws:
        subscribe(ws)
        frame = ws.receive_json()
        clock[0] += admin_http.SESSION_SECONDS
        ack(ws, frame)
        close_code(ws, 4403)
