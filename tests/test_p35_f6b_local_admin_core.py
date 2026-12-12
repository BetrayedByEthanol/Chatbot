"""Client-side contract and native widget regressions without a provider."""
from datetime import datetime,timezone
import json
import os
from uuid import uuid4

import pytest

from persona_agent.local_admin_core import (
    UserAdmin,ClientError,PendingApproval,_assert_preview,normalized_change,
    IssuedCredential,USER_ACTIONS,
)
from persona_agent.local_admin_ui import action_fields,form_change,error_message


def valid_preview(req,instance,**overrides):
    return {"type":req["action"],"request_id":req["request_id"],
        "change":req["change"],"status":"PENDING","approval_sha256":"a"*64,
        "instance_id":str(instance),"generation":1,
        "execution_authorized":False,**overrides}


def test_form_fields_cover_fixed_actions_and_cannot_supply_authority():
    for action in USER_ACTIONS:
        assert action_fields(action)
        assert not {f[0] for f in action_fields(action)} & {"user_id","instance_id","actor","token"}
    goal=uuid4()
    values={name:default for name,_,_,default in action_fields("CREATE_GOAL")}
    values.update(title="Walk",desired_outcome="Walk regularly",success_criterion="Two walks")
    result=form_change("CREATE_GOAL",values,new_id=goal)
    assert result=={"goal_id":str(goal),"title":"Walk","desired_outcome":"Walk regularly",
                    "success_criterion":"Two walks","horizon":"OPEN"}
    assert normalized_change("CREATE_GOAL",result)["goal_id"]==str(goal)
    assert form_change("CANCEL_OPERATION",{"target_id":str(goal),"expected_version":"0"})=={
        "target_id":str(goal),"expected_version":0}
    with pytest.raises(ClientError):
        form_change("CANCEL_OPERATION",{"target_id":str(goal),"expected_version":"0","actor":"fake"})
    with pytest.raises(ValueError):
        normalized_change("CANCEL_OPERATION",{"target_id":str(goal),"expected_version":0,"force":True})


def test_exact_preview_is_detached_and_confirmed_not_edited():
    instance,target=uuid4(),uuid4()
    sent=[]
    def send(request):
        sent.append(request)
        if request["action"].endswith("_preview"):
            return valid_preview(request,instance)
        return {"type":"operational_admin_receipt","request_id":request["request_id"]}
    client=UserAdmin(None,"bearer",send=send)
    fields={"target_id":str(target),"expected_version":1}
    client.prepare("CANCEL_OPERATION",fields)
    original=client.pending
    fields["expected_version"]=50
    detached=client.pending.change
    detached["target_id"]=str(uuid4())
    assert client.pending.change["expected_version"]==1
    assert client.pending.change["target_id"]==str(target)
    assert json.loads(original.review_json)["instance_id"]==str(instance)
    with pytest.raises(ClientError):
        client.approve()
    with pytest.raises(ClientError):
        client.prepare("CANCEL_OPERATION",fields)
    assert len(sent)==1
    client.approve(confirmed=True)
    assert sent[-1]=={"action":"operational_admin_approve","request_id":original.request_id,
                     "approval_sha256":"a"*64}
    client.receipt()
    assert sent[-1]=={"action":"operational_admin_receipt","request_id":original.request_id}
    client.discard()
    assert client.pending is None
    assert "bearer" not in repr(original)


def test_lost_preview_keeps_request_id_and_failed_retry_clears_digest():
    instance=uuid4()
    sent=[]
    def send(request):
        sent.append(request)
        if len(sent) in (1,3):
            raise TimeoutError("do not display private provider error")
        return valid_preview(request,instance)
    client=UserAdmin(None,"bearer",send=send)
    with pytest.raises(TimeoutError):
        client.prepare("RETRACT_MEMORY",{"target_id":str(uuid4()),"expected_version":1})
    assert client.pending is not None and client.pending.digest is None
    client.preview()
    assert sent[0]==sent[1]
    assert client.pending.digest=="a"*64
    with pytest.raises(TimeoutError):
        client.preview()
    assert sent[1]==sent[2] and client.pending.digest is None
    with pytest.raises(ClientError):
        client.approve(confirmed=True)


@pytest.mark.parametrize("kind",["wrong-change","wrong-request","wrong-scope","stale"])
def test_untrusted_or_stale_preview_cannot_enable_apply(kind):
    instance=uuid4()
    def send(req):
        value=valid_preview(req,instance)
        if kind=="wrong-change":
            value["change"]={**req["change"],"expected_version":99}
        elif kind=="wrong-request":
            value["request_id"]=str(uuid4())
        elif kind=="wrong-scope":
            value["generation"]=0
        else:
            value["expected_version_matches"]=False
        return value
    client=UserAdmin(None,"bearer",send=send)
    fields={"target_id":str(uuid4()),"expected_version":1}
    if kind=="stale":
        assert client.prepare("CANCEL_TASK",fields)["expected_version_matches"] is False
    else:
        with pytest.raises(ClientError):
            client.prepare("CANCEL_TASK",fields)
    assert client.pending.digest is None
    with pytest.raises(ClientError):
        client.approve(confirmed=True)


def test_consent_exact_retry_and_presence_require_explicit_scope():
    instance,principal=uuid4(),uuid4()
    requests=[]
    def send(req):
        requests.append(req)
        if req["action"]=="operational_admin_health":
            return {"type":"operational_admin_health","instance_id":str(instance),"generation":2}
        return {"type":"ok"}
    client=UserAdmin(None,"bearer",send=send)
    with pytest.raises(ClientError):
        client.prepare_consent(str(principal),"OBSERVER","MEMORY",100)
    with pytest.raises(ClientError):
        client.presence(confirmed=True)
    assert not requests
    client.read("health")
    assert client.scope=={"instance_id":str(instance),"generation":2}
    request=client.prepare_consent(str(principal),"OBSERVER","MEMORY",100)
    assert request["private_capture"] is request["private_export"] is False
    with pytest.raises(ClientError):
        client.consent()
    client.consent(confirmed=True)
    client.consent(confirmed=True)
    assert requests[1]==requests[2]==request
    assert len(requests)==3
    with pytest.raises(ClientError):
        client.revoke_consent(str(uuid4()))
    client.presence(confirmed=True)
    assert requests[-1]["action"]=="presence"


def test_secret_issued_repr_and_error_redaction():
    credential=IssuedCredential("application",uuid4(),datetime.now(timezone.utc),"secret-token")
    assert "secret-token" not in repr(credential)
    assert "secret-token" not in error_message(RuntimeError("secret-token"))


def test_native_window_does_not_disclose_late_private_read_or_stop_runtime(tmp_path,monkeypatch):
    required=os.environ.get("PERSONA_REQUIRE_GUI_TEST")=="1"
    try:
        import tkinter as tk
    except ImportError:
        if required:
            pytest.fail("Tk is required for the native GUI smoke gate")
        pytest.skip("Tk unavailable")
    try:
        root=tk.Tk()
    except tk.TclError:
        if required:
            pytest.fail("Xvfb or graphical session is required for the GUI smoke gate")
        pytest.skip("local graphical session or Xvfb required")
    from persona_agent.local_admin_ui import AdminWindow
    import threading,time
    calls=[]
    monkeypatch.setattr("persona_agent.local_admin_ui.control",lambda *a,**kw:calls.append(a))
    window=None
    release=threading.Event()
    entered=threading.Event()
    try:
        window=AdminWindow(root,tmp_path,env={})
        root.update()
        assert [window.tabs.tab(tab,"text") for tab in window.tabs.tabs()]==[
            "Runtime","Inspection","User controls","Consent","Configuration","Persona role","Credentials","Lifecycle","Reconciliation","Retention","Publishing grant","Procedure retry","Global health"]
        assert calls==[]
        # Merely visiting the new trusted-operator page must not connect,
        # load a shared definition, or acquire configuration authority.
        # AdminWindow.tab() returns the nested content frame, not the
        # direct Notebook child. Resolve the real managed tab identifier.
        role_tab=next(tab for tab in window.tabs.tabs()
                      if window.tabs.tab(tab,"text")=="Persona role")
        window.tabs.select(role_tab)
        root.update()
        assert window.tabs.select()==role_tab
        assert window.role_admin is None and window.role_snapshot is None
        assert window.role_scope.get()=="Definition operator: not loaded"
        assert not window.busy and calls==[]
        for name in ("Retention","Publishing grant","Procedure retry","Global health"):
            managed=next(tab for tab in window.tabs.tabs() if window.tabs.tab(tab,"text")==name)
            window.page_choice.set(name)
            window.select_page()
            root.update()
            assert window.tabs.select()==managed and window.page_choice.get()==name
            assert window.retention_admin is None and window.publish_grant_admin is None
            assert window.diagnostic_retention_admin is None and window.diagnostic_retention_snapshot is None
            assert window.diagnostic_retention_age.get()=="" and window.diagnostic_retention_cutoff.get()==""
            if name=="Retention":
                with pytest.raises(ClientError,match="List and select"):
                    # Bypass authority loading to verify missing selection
                    # cannot send a planning request.
                    with monkeypatch.context() as patch:
                        patch.setattr(window,"require_retention",lambda:None)
                        window.retention_plan()
            assert window.publish_grant_snapshot is None and window.retention_records=={}
            assert window.global_health_admin is None and window.user is None
            assert not window.busy and calls==[]
        window.tabs.select(2)
        root.update()
        assert window.page_choice.get()=="User controls"
        for action in USER_ACTIONS:
            window.action.set(action)
            window.make_form()
            assert set(window.field_vars)=={f[0] for f in action_fields(action)}
        oid,tid=uuid4(),uuid4()
        window.render("Inspection: operations",{"records":[{"operation_id":str(oid),"task_id":str(tid),
            "version":4,"status":"RUNNING"}]},source="inspection-metadata:operations")
        assert window.rows["0"]==("OPERATION",str(oid),4)
        window.render("Private test",{"content":"private fixture"},private=True,source="inspection-private")
        assert "private fixture" in window.result.get("1.0","end")
        assert window.clear_timer is not None
        window.tabs.select(1)
        root.update()
        assert "private fixture" not in window.result.get("1.0","end")
        def late():
            entered.set()
            assert release.wait(5)
            return {"content":"late secret"}
        window.job("Private delayed",late,private=True,source="inspection-private")
        assert entered.wait(1)
        window.tabs.select(0)
        root.update()
        release.set()
        deadline=time.monotonic()+3
        while window.busy and time.monotonic()<deadline:
            root.update()
            time.sleep(.02)
        assert not window.busy
        assert "late secret" not in window.result.get("1.0","end")
        window.close()
        window=None
        assert calls==[]
    finally:
        release.set()
        if window is not None:
            # Failed assertions must not block headless CI on a modal
            # close-warning while a synthetic request is still in flight.
            window.busy=False
            window.close()


def test_runtime_workers_do_not_inherit_operator_client_configuration():
    from persona_agent.local_runtime import service_environment
    source={"PERSONA_APPLICATION_DSN":"runtime-db","PERSONA_APPLICATION_MODEL":"local",
            "PERSONA_APPLICATION_TOKEN":"user-token","PERSONA_INSPECTION_DSN":"inspection-db",
            "PERSONA_INSPECTION_TOKEN":"inspection-token","PERSONA_ADMIN_DSN":"admin-db",
            "PERSONA_SESSION_ISSUER_DSN":"issuer-db","PERSONA_MODEL_ADMIN_DSN":"model-admin-db",
            "PERSONA_ROLE_DSN":"role-db","PERSONA_ROLE_DEFINITION_ID":"definition",
            "PERSONA_ROLE_AUDIT_USER_ID":"audit-user","PERSONA_ROLE_AUDIT_INSTANCE_ID":"audit-instance",
            "PERSONA_ROLE_PRINCIPAL_ID":"role-principal",
            "PERSONA_GLOBAL_HEALTH_DSN":"global-health-db",
            "PERSONA_GLOBAL_HEALTH_PRINCIPAL_ID":"global-health-principal",
            "PERSONA_DIAGNOSTIC_COLLECTION_USER_ID":"diagnostic-scope"}
    result=service_environment(source)
    assert result=={"PERSONA_APPLICATION_DSN":"runtime-db","PERSONA_APPLICATION_MODEL":"local",
                    "PERSONA_DIAGNOSTIC_COLLECTION_USER_ID":"diagnostic-scope"}


def test_verified_scope_mismatch_cannot_authorize():
    instance,other=uuid4(),uuid4()
    def send(req):
        if req["action"]=="operational_admin_health":
            return {"type":"operational_admin_health","instance_id":str(instance),"generation":1}
        return valid_preview(req,other)
    client=UserAdmin(None,"bearer",send=send)
    client.read("health")
    with pytest.raises(ClientError):
        client.prepare("CANCEL_TASK",{"target_id":str(uuid4()),"expected_version":1})
    assert client.pending.digest is None
