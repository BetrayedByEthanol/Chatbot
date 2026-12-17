"""ADM-7: built React + actual browser/HTTP/WebSocket/Unix IPC + PostgreSQL.

Explicit acceptance entry point (not collected by the general pytest suite).
Only a new, empty, dedicated loopback CI database may be migrated.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import secrets
import socket
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict
import pytest
import uvicorn
from playwright.sync_api import sync_playwright, expect

from conftest import apply_test_migrations
from credential_fixture import MemoryCredentials
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.admin_credentials import CredentialAdmin
from persona_agent.admin_evaluation import EvaluationController
from persona_agent.admin_http import COOKIE, PREFIX, create_admin_api
from persona_agent.admin_runtime import RuntimeController
from persona_agent.application_contracts import InspectionContent
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.diagnostic_collection import collect_diagnostics
from persona_agent.diagnostics import (
    DiagnosticBuffer, DiagnosticCode, DiagnosticDomain, DiagnosticEvent,
    DiagnosticOutcome, DiagnosticReason, Severity,
)
from persona_agent.inspection import revoke_inspection_session
from persona_agent.inspection_consent import revoke_inspection_consent
from persona_agent.memory import admit_memory
from persona_agent.local_transport import control
from test_mvp07a_application import provision
from test_p35_f1_inspection import operator
from test_p35_f2a_developer_cli import credential
from test_p35_f2b_private_diagnostics import private_token
from test_p35_f6a_local_runtime import Running
from test_phase1_conversation import FakeGateway, actor, call, seed
from test_phase2_memory import candidate, turn

ROOT = Path(__file__).resolve().parents[1]
LOGIN = "Connect to local administration"


@pytest.fixture(scope="module")
def browser_dsn():
    assert os.environ.get("ADM_ACCEPTANCE_DISPOSABLE") == "1", (
        "explicit disposable acceptance environment required"
    )
    dsn = os.environ["TEST_DATABASE_URL"]
    info = conninfo_to_dict(dsn)
    assert info.get("host") == "127.0.0.1" and info.get("dbname") == "adm_browser_ci"
    assert not any(key.startswith("PG") for key in os.environ), "clear ambient libpq overrides"
    assert not {"service", "hostaddr", "options"} & info.keys()
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.info.dbname == "adm_browser_ci"
        assert conn.execute("""SELECT count(*) FROM pg_class c JOIN pg_namespace n
            ON n.oid=c.relnamespace WHERE n.nspname='public'""").fetchone() == (0,)
    apply_test_migrations(dsn)
    return dsn


def response_for(path, method):
    return lambda r: urlsplit(r.url).path == PREFIX + path and r.request.method == method


def heading(page, name):
    return page.get_by_role("heading", level=1, name=name, exact=True)


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def browser_login(page, kind, token, title):
    expect(heading(page, LOGIN)).to_be_visible()
    page.get_by_label("Authority", exact=True).select_option(kind)
    page.get_by_label("Credential", exact=True).fill(token)
    with page.expect_response(response_for("/session", "POST")) as response:
        button(page, "Connect").click()
    assert response.value.status == 200
    expect(heading(page, title)).to_be_visible()
    cookies = [c for c in page.context.cookies() if c["name"] == COOKIE]
    assert len(cookies) == 1 and cookies[0]["httpOnly"]
    assert cookies[0]["sameSite"] == "Strict" and cookies[0]["value"] != token
    assert page.evaluate("localStorage.length + sessionStorage.length") == 0
    assert token not in page.url


def disconnect(page, base):
    with page.expect_response(response_for("/logout", "POST")) as response:
        button(page, "Disconnect / change authority").click()
    assert response.value.status == 204
    expect(heading(page, LOGIN)).to_be_visible()
    assert page.request.get(base + PREFIX + "/session").status == 401


def navigate(page, label, title, path, method="GET"):
    with page.expect_response(response_for(path, method)) as response:
        page.get_by_role("navigation", name="Dashboard pages").get_by_role(
            "button", name=label, exact=True).click()
    assert response.value.status == 200, f"page owner request failed: {path}"
    expect(heading(page, title)).to_be_visible()


def collect(dsn, uid, iid, domain):
    buffer = DiagnosticBuffer()
    assert buffer.emit(DiagnosticEvent(uid, iid, uuid4(), Severity.INFO,
        domain, DiagnosticCode.DECISION, DiagnosticOutcome.SUCCESS, DiagnosticReason.COMPLETED))
    call(dsn, collect_diagnostics, operator(uid), iid, buffer)


def test_integrated_dashboard(browser_dsn, tmp_path, monkeypatch):
    dsn = browser_dsn
    dist = ROOT / "dashboard" / "dist"
    assert (dist / "index.html").is_file(), "build the production dashboard first"
    uid, iid, _ = seed(dsn, two=True)
    foreign_uid, foreign_iid = seed(dsn)
    inspection = credential(dsn, uid, iid)
    app_token = provision(dsn, uid, iid)
    conversation = uuid4()
    source = turn(dsn, uid, iid, conversation, "My favorite drink is tea.")
    saved = call(dsn, admit_memory, actor(uid), candidate(iid, conversation, source))
    collect(dsn, uid, iid, DiagnosticDomain.CONVERSATION)
    collect(dsn, foreign_uid, foreign_iid, DiagnosticDomain.TOOL)

    gateway = FakeGateway()
    owner = AuthenticatedTextApplication(dsn, gateway)
    buffer = DiagnosticBuffer(minimum_level=Severity.INFO)
    runtime = RuntimeController(tmp_path / "r", env={})
    evaluation = EvaluationController(runtime.directory, root=tmp_path)
    credentials = CredentialAdmin(dsn=dsn,
        authority=LocalConfigurationAuthority(uid, iid, uuid4()), backend=MemoryCredentials())
    op_token, config_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    from persona_agent.local_runtime import Settings
    from test_phase1_model_gateway import FakeHTTPResponse
    def tags(req,*,timeout):
        assert req.full_url=="http://127.0.0.1:11434/api/tags" and req.get_method()=="GET"
        return FakeHTTPResponse(b'{"models":[{"model":"qwen3.5:9b","size":6600000000}]}')
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",tags)
    running = Running(runtime.directory, owner, diagnostics=buffer,settings=Settings.from_env({
        "PERSONA_APPLICATION_DSN":dsn,"PERSONA_APPLICATION_MODEL":"qwen3.5:9b",
        "PERSONA_LOCAL_WORKERS":"text","PERSONA_CONVERSATION_TIMEOUT_SECONDS":"90",
        "PERSONA_CONVERSATION_THINKING":"off"}))
    server = None
    thread = None
    try:
        # Prove the fixture exposes real startup settings before testing
        # the HTTP projection and the browser. The discovered catalog is
        # not evidence of the model used by the running supervisor.
        report = control(runtime.directory, "model-settings")
        assert report["state"] == "RUNNING"
        assert report["settings"]["routing"] == "legacy"
        conversation_binding = next(row for row in report["settings"]["bindings"]
                                    if row["role"] == "conversation")
        assert conversation_binding["model"] == "qwen3.5:9b"
        assert conversation_binding["timeout_seconds"] == 90
        assert conversation_binding["thinking"] == "off"
        # Bind the actual socket before serving; no externally accessible host.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(32)
            port = listener.getsockname()[1]
            base = f"http://127.0.0.1:{port}"
            api = create_admin_api(dsn=dsn, directory=runtime.directory, instance_id=iid,
                port=port, dashboard_dir=dist, runtime_controller=runtime,
                operator_digest=hashlib.sha256(op_token.encode("ascii")).digest(),
                credential_admin=credentials,
                configuration_digest=hashlib.sha256(config_token.encode("ascii")).digest(),
                evaluation_controller=evaluation)
            server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=port,
                workers=1, proxy_headers=False, access_log=False, log_level="warning",
                ws="websockets", ws_max_size=1024, ws_max_queue=1,
                timeout_graceful_shutdown=5))
            thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            until = monotonic() + 10
            while not server.started and thread.is_alive() and monotonic() < until:
                sleep(.025)
            assert server.started

            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                page.set_default_timeout(15_000)
                errors = []
                page.on("pageerror", lambda _: errors.append("uncaught JavaScript exception"))
                try:
                    response = page.goto(base)
                    assert response and response.status == 200
                    assert response.headers["cache-control"] == "no-store"
                    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
                    expect(heading(page, LOGIN)).to_be_visible()
                    assert page.request.get(base + PREFIX + "/runtime/status").status == 401

                    # Operator authority and real supervisor metadata change.
                    browser_login(page, "operator", op_token, "Runtime management")
                    expect(page.get_by_text("RUNNING", exact=True).first).to_be_visible(timeout=15_000)
                    assert page.request.get(base + PREFIX + "/models").status == 403
                    assert page.request.get(base + PREFIX + "/instances/" + str(iid)).status == 403
                    navigate(page, "Diagnostic configuration", "Diagnostic configuration", "/runtime/diagnostics")
                    page.get_by_label("New application level").select_option("DEBUG")
                    button(page, "Preview level change").click()
                    assert buffer.minimum_level == Severity.INFO
                    with page.expect_response(response_for("/runtime/diagnostics/action", "POST")) as changed:
                        button(page, "Confirm change").click()
                    assert changed.value.status == 200
                    expect(page.get_by_text("Owner readback: DEBUG. APPLIED", exact=True)).to_be_visible()
                    assert buffer.minimum_level == Severity.DEBUG

                    # Evaluation is visible, but cannot run alongside this owned supervisor.
                    navigate(page, "Behavioral testing", "Behavioral testing & model comparisons", "/evaluation/status")
                    expect(button(page, "Start test")).to_be_disabled()
                    page.get_by_label("I authorize this offline synthetic test workload", exact=False).check()
                    with page.expect_response(response_for("/evaluation/start", "POST")) as denied:
                        button(page, "Start test").click()
                    assert denied.value.status == 409
                    assert evaluation.status().state == "IDLE"
                    assert not (tmp_path / "artifacts").exists()
                    disconnect(page, base)

                    # Configuration authority, actual registry/credential/budget owners.
                    with page.expect_response(response_for("/models/runtime", "GET")) as runtime_report, \
                            page.expect_response(response_for("/models/installed", "POST")) as catalog:
                        browser_login(page, "configuration", config_token, "Model registry")
                    assert runtime_report.value.status == 200
                    assert runtime_report.value.json() == report, "HTTP startup model projection differs from supervisor"
                    assert catalog.value.status == 200
                    discovered = catalog.value.json()
                    assert discovered["status"] == "AVAILABLE"
                    assert discovered["models"] == [{"model": "qwen3.5:9b", "size_bytes": 6600000000}]
                    expect(page.get_by_text("revision 0", exact=False).first).to_be_visible(timeout=15_000)
                    assert page.request.get(base + PREFIX + "/runtime/status").status == 403
                    expect(page.get_by_role("heading",name="Running model configuration",exact=True)).to_be_visible()
                    running_table = page.get_by_role("table", name="Running model configuration", exact=True)
                    expect(running_table).to_be_visible(timeout=15_000)
                    for name in ("Model", "Timeout (seconds)", "Thinking"):
                        expect(running_table.get_by_role("columnheader", name=name, exact=True)).to_be_visible()
                    conversation_row = running_table.get_by_role("row").filter(has_text="CONVERSATION")
                    expect(conversation_row).to_have_count(1)
                    for value in ("qwen3.5:9b", "90", "off"):
                        expect(conversation_row.get_by_role("cell", name=value, exact=True)).to_be_visible()
                    expect(page.get_by_text("Legacy routing is running.",exact=False)).to_be_visible()
                    # Fresh registry: a direct save creates provider, dedicated
                    # profile and policy together, without visiting advanced editors.
                    installed = page.get_by_role("combobox", name="Installed model for CONVERSATION", exact=True)
                    expect(installed).to_be_visible()
                    expect(installed.locator('option[value="qwen3.5:9b"]')).to_have_count(1)
                    installed.select_option("qwen3.5:9b")
                    expect(installed).to_have_value("qwen3.5:9b")
                    # Select the direct assignment row rather than the ancestor overview panel.
                    row=page.get_by_role("heading",name="CONVERSATION",exact=True).locator("..")
                    expect(row.get_by_label("Exact model tag", exact=True)).to_have_value("qwen3.5:9b")
                    review_button=row.get_by_role("button",name="Save assignment (review)",exact=True)
                    review_button.scroll_into_view_if_needed()
                    before_scroll=page.evaluate("window.scrollY")
                    before_top=review_button.evaluate("(el)=>el.getBoundingClientRect().top")
                    with page.expect_response(response_for("/models/preview", "POST")) as prepared:
                        review_button.click()
                    assert prepared.value.status == 200
                    assert prepared.value.json()["plan"]["edit"]["model"] == "qwen3.5:9b"
                    expect(page.get_by_role("dialog",name="Exact edit preview",exact=True)).to_be_visible()
                    assert abs(page.evaluate("window.scrollY")-before_scroll)<20
                    with page.expect_response(response_for("/models/apply","POST")) as applied:
                        button(page,"Confirm edit").click()
                    assert applied.value.status==200
                    expect(page.get_by_text("Registry revision committed.",exact=True)).to_be_visible()
                    expect(review_button).to_be_enabled()
                    expect(review_button).to_be_focused()
                    assert abs(review_button.evaluate("(el)=>el.getBoundingClientRect().top")-before_top)<20
                    saved_registry=page.request.get(base+PREFIX+"/models").json()["spec"]
                    assert len(saved_registry["providers"])==len(saved_registry["profiles"])==len(saved_registry["policies"])==1
                    assert saved_registry["profiles"][0]["model"]=="qwen3.5:9b"
                    navigate(page, "Model credentials", "Protected model credentials", "/credentials")
                    expect(page.get_by_text("No registered cloud credential references.", exact=False)).to_be_visible()
                    navigate(page, "Budgets & usage", "Resource budgets & model usage", "/budgets")
                    expect(page.get_by_text("No configured budget policy.", exact=False)).to_be_visible()
                    disconnect(page, base)

                    # Real authenticated lifecycle preview/receipt, no implied departure.
                    browser_login(page, "lifecycle", app_token.token, "Persona selection & presence")
                    expect(button(page, "Preview departure")).to_be_enabled(timeout=15_000)
                    button(page, "Preview departure").click()
                    expect(button(page, "Confirm depart")).to_be_visible()
                    with psycopg.connect(dsn, autocommit=True) as conn:
                        assert conn.execute("SELECT mode FROM persona_selection WHERE user_id=%s",
                            (uid,)).fetchone() == ("FOREGROUND",)
                    with page.expect_response(response_for("/lifecycle/approve", "POST")) as departed:
                        button(page, "Confirm depart").click()
                    assert departed.value.status == 200
                    expect(button(page, "Preview return")).to_be_enabled(timeout=15_000)
                    with psycopg.connect(dsn, autocommit=True) as conn:
                        assert conn.execute("SELECT mode FROM persona_selection WHERE user_id=%s",
                            (uid,)).fetchone() == ("BACKGROUND",)
                    button(page, "Preview return").click()
                    with page.expect_response(response_for("/lifecycle/approve", "POST")) as returned:
                        button(page, "Confirm return").click()
                    assert returned.value.status == 200
                    expect(button(page, "Preview departure")).to_be_enabled(timeout=15_000)
                    disconnect(page, base)

                    # Application controls are a different session from lifecycle/operator.
                    browser_login(page, "application", app_token.token, "Operational controls")
                    assert page.request.get(base + PREFIX + "/runtime/status").status == 403
                    assert page.request.get(base + PREFIX + "/models").status == 403
                    disconnect(page, base)

                    # Read all inspection entry points; cross-instance and private reads denied.
                    browser_login(page, "inspection", inspection.token, "Instance overview")
                    expect(page.get_by_text("FOREGROUND", exact=True).first).to_be_visible(timeout=15_000)
                    assert page.request.get(base + PREFIX + "/instances/" + str(foreign_iid)).status == 403
                    assert page.request.get(base + PREFIX + "/evaluation/status").status == 403
                    navigate(page, "Turn diagnostics", "Turn diagnostics", "/turns/page", "POST")
                    # Execution diagnostics opens the queue tab, not the lifecycle tab.
                    navigate(page, "Execution diagnostics", "Execution diagnostics", "/execution/queue", "POST")
                    with page.expect_response(response_for("/execution/overview", "GET")) as overview:
                        button(page, "Lifecycle & alignment").click()
                    assert overview.value.status == 200
                    navigate(page, "Persona state", "Persona state", "/persona-state/history", "POST")
                    navigate(page, "Memory & workflow", "Memory & workflow", "/memory-workflow/page", "POST")
                    expect(page.get_by_text(str(saved.memory_id), exact=False).first).to_be_visible()
                    assert page.get_by_text("tea", exact=True).count() == 0
                    with page.expect_response(response_for("/memory-workflow/private", "POST")) as private_denied:
                        button(page, "Read eligible private values").click()
                    assert private_denied.value.status == 403
                    assert page.get_by_role("heading", name="Private page", exact=True).count() == 0
                    navigate(page, "Logs & failures", "Logs & failures", "/diagnostics/page", "POST")
                    page.get_by_role("navigation", name="Dashboard pages").get_by_role(
                        "button", name="Live diagnostics", exact=True).click()
                    expect(heading(page, "Live diagnostics")).to_be_visible()
                    expect(page.get_by_text("Live · current", exact=True)).to_be_visible(timeout=20_000)
                    expect(page.locator("tbody tr").filter(has_text="CONVERSATION")).to_have_count(1)
                    assert page.locator("tbody tr").filter(has_text="TOOL").count() == 0
                    call(dsn, revoke_inspection_session, operator(uid), inspection.session_id)
                    expect(heading(page, LOGIN)).to_be_visible(timeout=20_000)
                    assert page.get_by_role("navigation", name="Dashboard pages").count() == 0

                    # A separate, real consent grant permits an exact private read, then
                    # withdrawal clears it without a browser reload or a new inference.
                    _, _, grant, private = private_token(dsn, uid, iid, InspectionContent.MEMORY)
                    browser_login(page, "inspection", private.token, "Instance overview")
                    navigate(page, "Memory & workflow", "Memory & workflow", "/memory-workflow/page", "POST")
                    with page.expect_response(response_for("/memory-workflow/private", "POST")) as read:
                        button(page, "Read eligible private values").click()
                    assert read.value.status == 200
                    expect(page.get_by_role("heading", name="Private page", exact=True)).to_be_visible()
                    expect(page.get_by_text("tea", exact=True)).to_be_visible()
                    call(dsn, revoke_inspection_consent, operator(uid), grant.grant_id)
                    expect(page.get_by_role("heading", name="Private page", exact=True)).to_have_count(0, timeout=15_000)
                    assert page.get_by_text("tea", exact=True).count() == 0
                    assert page.evaluate("localStorage.length + sessionStorage.length") == 0
                    assert not errors, "browser reported uncaught JavaScript exceptions"
                finally:
                    context.close()
                    browser.close()
            assert running.child.terminated == 0 and runtime.status().state == "RUNNING"
            assert not gateway.calls, "inspection and admin controls must not invoke inference"
            with psycopg.connect(dsn, autocommit=True) as conn:
                assert conn.execute("SELECT mode FROM persona_selection WHERE user_id=%s",
                    (uid,)).fetchone() == ("FOREGROUND",)
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
        assert runtime.status().state == "RUNNING" and running.child.terminated == 0
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=10)
        running.close()


def test_integrated_unified_dashboard(browser_dsn,tmp_path,monkeypatch):
    dsn=browser_dsn
    uid,iid=seed(dsn)
    from persona_agent.application_auth import issue_application_session,issue_lifecycle_recovery_session
    from persona_agent.lifecycle import TrustedPlatformActor
    platform=TrustedPlatformActor(user_id=uid,source_id="test.dashboard-recovery")
    inspection=credential(dsn,uid,iid)
    config=CredentialAdmin(dsn=dsn,authority=LocalConfigurationAuthority(uid,iid,uuid4()),backend=MemoryCredentials())
    runtime=RuntimeController(tmp_path/"u",env={})
    token=secrets.token_urlsafe(32)
    issuance=[]
    application_issuance=[]
    issued_recovery=[]
    def issue(ttl):
        issuance.append(ttl)
        with psycopg.connect(dsn,autocommit=True) as conn:
            generation,mode=conn.execute("SELECT generation,mode FROM persona_selection WHERE user_id=%s",(uid,)).fetchone()
            if mode=="BACKGROUND":
                recovery=issue_lifecycle_recovery_session(conn,platform,iid,generation,ttl_seconds=ttl)
                issued_recovery.append(recovery)
                return {"inspection":inspection.token,"lifecycle":recovery.token}
            application=issue_application_session(conn,platform,iid,generation,ttl_seconds=ttl)
            return {"inspection":inspection.token,"application":application.token}
    def issue_application(ttl,generation):
        with psycopg.connect(dsn,autocommit=True) as conn:
            application=issue_application_session(conn,platform,iid,generation,ttl_seconds=ttl)
            application_issuance.append(application)
            return application.token
    from persona_agent.admin_deployment import RoutingView
    class Deployment:
        def view(self):
            return RoutingView(routing="legacy",model="test",revision="0"*64)
    from test_phase1_model_gateway import FakeHTTPResponse
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",
        lambda *args,**kwargs:FakeHTTPResponse(b'{"models":[{"model":"test","size":100}]}'))
    gateway=FakeGateway()
    running=Running(runtime.directory,AuthenticatedTextApplication(dsn,gateway))
    server=thread=None
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1",0));listener.listen(32)
            port=listener.getsockname()[1]
            base=f"http://127.0.0.1:{port}"
            api=create_admin_api(dsn=dsn,directory=runtime.directory,instance_id=iid,
                port=port,dashboard_dir=ROOT/"dashboard"/"dist",runtime_controller=runtime,
                operator_digest=hashlib.sha256(token.encode()).digest(),
                credential_admin=config,configuration_digest=hashlib.sha256(b"separate-unused").digest(),
                unified_issuer=issue,deployment=Deployment(),unified_application_issuer=issue_application)
            server=uvicorn.Server(uvicorn.Config(api,host="127.0.0.1",port=port,
                workers=1,proxy_headers=False,access_log=False,log_level="warning",
                timeout_graceful_shutdown=5))
            thread=Thread(target=server.run,kwargs={"sockets":[listener]},daemon=True)
            thread.start()
            until=monotonic()+10
            while not server.started and thread.is_alive() and monotonic()<until:
                sleep(.025)
            assert server.started
            with sync_playwright() as pw:
                browser=pw.chromium.launch(headless=True)
                context=browser.new_context()
                try:
                    page=context.new_page()
                    page.goto(base)
                    expect(page.get_by_text("Use the single local administrator credential",exact=False)).to_be_visible(timeout=15_000)
                    assert page.get_by_label("Authority",exact=True).count()==0
                    page.get_by_label("Credential",exact=True).fill(token)
                    with page.expect_response(response_for("/session","POST")) as logged:
                        button(page,"Connect").click()
                    assert logged.value.status==200 and issuance==[28800]
                    assert logged.value.json()=={"kind":"admin","instance_id":str(iid)}
                    expect(heading(page,"Runtime management")).to_be_visible()
                    nav=page.get_by_role("navigation",name="Dashboard pages")
                    for label in ("Model registry","Model credentials","Budgets & usage","Live diagnostics",
                                  "Behavioral testing","Persona selection","Operational controls","Instance overview"):
                        expect(nav.get_by_role("button",name=label,exact=True)).to_be_visible()
                    navigate(page,"Model registry","Model registry","/models")
                    expect(page.get_by_role("heading",name="Deployment routing",exact=True)).to_be_visible(timeout=15_000)
                    expect(page.get_by_text("Saved: legacy",exact=False)).to_be_visible()
                    navigate(page,"Instance overview","Instance overview","/instances/"+str(iid))
                    expect(page.get_by_text("FOREGROUND",exact=True).first).to_be_visible(timeout=15_000)
                    navigate(page,"Persona selection","Persona selection & presence","/lifecycle/list","POST")
                    expect(button(page,"Preview departure")).to_be_enabled(timeout=15_000)
                    assert button(page,"Preview switch").count()==0
                    # Reconnect after confirmed departure. The new browser
                    # session has only a permanently restricted recovery bearer.
                    button(page,"Preview departure").click()
                    with page.expect_response(response_for("/lifecycle/approve","POST")) as departed:
                        button(page,"Confirm depart").click()
                    assert departed.value.status==200
                    assert departed.value.json()["receipt"]["mode"]=="BACKGROUND"
                    expect(button(page,"Preview return")).to_be_enabled()
                    button(page,"Disconnect").click()
                    expect(heading(page,LOGIN)).to_be_visible()
                    page.get_by_label("Credential",exact=True).fill(token)
                    with page.expect_response(response_for("/session","POST")) as reconnected:
                        button(page,"Connect").click()
                    assert reconnected.value.status==200 and len(issued_recovery)==1
                    assert issued_recovery[0].token not in reconnected.value.text()
                    navigate(page,"Persona selection","Persona selection & presence","/lifecycle/list","POST")
                    expect(button(page,"Preview return")).to_be_enabled(timeout=15_000)
                    denied=page.request.post(base+PREFIX+"/rename/preview",headers={"Origin":base},
                        data={"request_id":str(uuid4()),"change":{"action":"RENAME_PERSONA",
                            "target_id":str(iid),"expected_version":1,"new_label":"Denied"}})
                    assert denied.status==409 and not application_issuance
                    button(page,"Preview return").click()
                    with page.expect_response(response_for("/lifecycle/approve","POST")) as returned:
                        button(page,"Confirm return").click()
                    assert returned.value.status==200 and returned.value.json()["receipt"]["mode"]=="FOREGROUND"
                    expect(button(page,"Preview departure")).to_be_enabled(timeout=15_000)
                    # Explicit application request after Return acquires a
                    # different Foreground credential without another login.
                    allowed=page.request.post(base+PREFIX+"/rename/preview",headers={"Origin":base},
                        data={"request_id":str(uuid4()),"change":{"action":"RENAME_PERSONA",
                            "target_id":str(iid),"expected_version":1,"new_label":"Preview only"}})
                    assert allowed.status==200 and len(application_issuance)==1
                    assert application_issuance[0].token!=issued_recovery[0].token
                    assert application_issuance[0].token not in allowed.text()
                    assert page.request.get(base+PREFIX+"/session").json()["kind"]=="admin"
                    nav.get_by_role("button",name="Operational controls",exact=True).click()
                    expect(heading(page,"Operational controls")).to_be_visible()
                    assert page.request.get(base+PREFIX+"/session").json()["kind"]=="admin"
                    assert issuance==[28800,28800]
                    assert page.evaluate("localStorage.length + sessionStorage.length")==0
                    button(page,"Disconnect").click()
                    expect(heading(page,LOGIN)).to_be_visible()
                    assert page.request.get(base+PREFIX+"/models").status==401
                finally:
                    context.close();browser.close()
            assert not gateway.calls
            server.should_exit=True
            thread.join(timeout=10)
            assert not thread.is_alive()
    finally:
        if server is not None:server.should_exit=True
        if thread is not None:thread.join(timeout=10)
        running.close()
