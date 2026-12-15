"""ADM-4B real owner HTTP integration: authority, exact approvals and recovery."""
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent import admin_http
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.operation_contracts import EffectClass
from persona_agent.operation_control import (acknowledge_cancel,complete_operation,
    mark_external_dispatched,reap_stale_operations,reconcile_unknown)
from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
from persona_agent.inspection import revoke_inspection_session
from test_admin_turns import client_for
from test_admin_http import login
from test_phase1_conversation import FakeGateway
from test_phase0_operations import (isolate_operation_queue,seed,pool,cmd,enqueue,claim,
    invoke,actor,operation,resources,platform)
from test_mvp07a_application import provision
from test_p35_f2a_developer_cli import credential
from test_p35_f1_inspection import operator,snapshot

PATH="/api/v1/admin/execution"
ACTIONS=PATH+"/actions"


def owner_client(dsn,iid,monkeypatch):
    gateway=FakeGateway()
    owner=AuthenticatedTextApplication(dsn,gateway)
    def exchange(directory,token,request,*,timeout):
        return owner.handle(json.dumps({"token":token,"request":request}).encode())
    monkeypatch.setattr(admin_http,"application_request",exchange)
    return client_for(dsn,iid),gateway


def draft(action,oid,version):
    return {"request_id":str(uuid4()),"change":{"action":action,"target_id":str(oid),
        "expected_version":str(version)}}


def preview(client,action,oid,version):
    response=client.post(ACTIONS+"/preview",json=draft(action,oid,version))
    assert response.status_code==200,response.text
    return response.json()


def bound(p):
    return {k:p[k] for k in ("request_id","change","approval_sha256","preview_binding")}


def confirm(client,p):
    return client.post(ACTIONS+"/approve",json={**bound(p),"confirmed":True})


def monitor(client):
    response=client.get(PATH+"/monitor")
    assert response.status_code==200,response.text
    return response.json()


def test_cancel_request_ack_exact_receipt_and_scope(dsn,monkeypatch):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    key=pool(dsn)
    first,second=cmd(iid,key),cmd(other,key)
    enqueue(dsn,uid,first)
    enqueue(dsn,foreign,second)
    lease=claim(dsn,"private-worker")
    assert lease.operation_id==first.operation_id
    app_token=provision(dsn,uid,iid)
    inspector=credential(dsn,uid,iid)
    client,gateway=owner_client(dsn,iid,monkeypatch)
    with client:
        assert client.get(PATH+"/monitor").status_code==401
        assert login(client,"inspection",inspector.token).status_code==200
        assert client.post(ACTIONS+"/preview",json=draft("CANCEL_OPERATION",first.operation_id,1)).status_code==403
        assert login(client,"application",app_token.token).status_code==200
        assert client.get(PATH+"/monitor").status_code==403
        assert client.post(ACTIONS+"/target",json={"kind":"OPERATION","target_id":str(second.operation_id)}).status_code==403
        assert client.post(ACTIONS+"/preview",json=draft("CANCEL_OPERATION",second.operation_id,0)).status_code==403
        target=client.post(ACTIONS+"/target",json={"kind":"OPERATION","target_id":str(first.operation_id)})
        assert target.status_code==200
        assert target.json()["version"]=="1" and target.json()["status"]=="RUNNING"
        assert "private-worker" not in repr(target.json())
        p=preview(client,"CANCEL_OPERATION",first.operation_id,1)
        assert p["expected_version_matches"] and not p["execution_authorized"]
        args=bound(p)
        assert client.post(ACTIONS+"/receipt",json=args).json()["status"]=="PENDING"
        assert client.post(ACTIONS+"/approve",json={**args,"confirmed":False}).status_code==403
        assert client.post(ACTIONS+"/approve",json={**args,"confirmed":True,"change":{
            **args["change"],"expected_version":"0"}}).status_code==403
        assert client.post(ACTIONS+"/approve",json={**args,"confirmed":True,"change":{
            **args["change"],"action":"RESUME_OPERATION"}}).status_code==403
        assert client.post(ACTIONS+"/approve",json={**args,"confirmed":True},
                           headers={"Origin":"http://evil.test"}).status_code==403
        # The existing rename endpoint cannot consume an execution binding.
        assert client.post("/api/v1/admin/rename/approve",json={
            **{k:args[k] for k in ("request_id","approval_sha256","preview_binding")},
            "confirmed":True}).status_code==403
        assert operation(dsn,first.operation_id)[0]=="RUNNING"
        response=confirm(client,p)
        assert response.status_code==200,response.text
        result=response.json()
        assert result["result_status"]=="CANCEL_REQUESTED" and not result["operation_stop_confirmed"]
        assert result["result_version"]=="2" and not result["execution_authorized"]
        assert confirm(client,p).json()["replayed"]
        assert resources(dsn,key)==1
        invoke(dsn,acknowledge_cancel,lease)
        history=client.post(ACTIONS+"/receipt",json=args).json()
        assert history["event_id"]==result["event_id"]
        assert history["result_status"]=="CANCEL_REQUESTED" and history["current_status"]=="CANCELLED"
        assert history["operation_stop_confirmed"] and resources(dsn,key)==0
        assert login(client,"inspection",inspector.token).status_code==200
        before=snapshot(dsn,uid)
        value=monitor(client)
        assert {e["event_type"] for e in value["recovery"]} >= {
            "operation.cancel_requested.v1","operation.cancelled.v1"}
        assert not value["unresolved"]
        assert str(second.operation_id) not in repr(value) and str(other) not in repr(value)
        assert snapshot(dsn,uid)==before
        invoke(dsn,revoke_inspection_session,operator(uid),inspector.session_id)
        assert client.get(PATH+"/monitor").status_code==403
    cleanup=claim(dsn,"foreign-cleanup")
    assert cleanup.operation_id==second.operation_id
    invoke(dsn,complete_operation,cleanup,result_ref="test")
    assert not gateway.calls


def test_resume_preserves_attempt_budget_and_rejects_stale_preview(dsn,monkeypatch):
    uid,iid,other=seed(dsn,two=True)
    key=pool(dsn)
    work=cmd(iid,key,max_attempts=2)
    enqueue(dsn,uid,work)
    first=claim(dsn,"first")
    assert first.operation_id==work.operation_id
    invoke(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=iid,target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
    assert invoke(dsn,reap_stale_operations)>=1
    assert operation(dsn,work.operation_id)[0]=="SUSPENDED"
    invoke(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=other,target_instance_id=iid,expected_generation=2,idempotency_key=str(uuid4())))
    token=provision(dsn,uid,iid,generation=3)
    inspector=credential(dsn,uid,iid)
    client,gateway=owner_client(dsn,iid,monkeypatch)
    with client:
        assert login(client,"inspection",inspector.token).status_code==200
        value=monitor(client)
        recovered,=[e for e in value["recovery"] if e["event_type"]=="operation.recovered.v1"]
        assert recovered["recorded_status"]=="SUSPENDED"
        assert value["unresolved"][0]["reserved_units"]=="0"
        assert login(client,"application",token.token).status_code==200
        version=operation(dsn,work.operation_id)[6]
        stale=preview(client,"RESUME_OPERATION",work.operation_id,version-1)
        assert not stale["expected_version_matches"]
        assert confirm(client,stale).status_code==409
        p=preview(client,"RESUME_OPERATION",work.operation_id,version)
        assert confirm(client,p).json()["result_status"]=="QUEUED"
        assert operation(dsn,work.operation_id)[1]==1 and resources(dsn,key)==0
        assert confirm(client,p).json()["replayed"]
        successor=claim(dsn,"second")
        assert successor.operation_id==work.operation_id and successor.attempt_count==2
        assert successor.selection_generation==3 and successor.claim_generation==first.claim_generation+1
        invoke(dsn,complete_operation,successor,result_ref="test")
        unsafe=preview(client,"RESUME_OPERATION",work.operation_id,operation(dsn,work.operation_id)[6])
        assert confirm(client,unsafe).status_code==409
    assert not gateway.calls


def test_unknown_external_quarantine_not_retryable(dsn,monkeypatch):
    uid,iid=seed(dsn)
    key=pool(dsn,capacity=1)
    work=cmd(iid,key,effect=EffectClass.EXTERNAL)
    enqueue(dsn,uid,work)
    lease=claim(dsn,"external-worker")
    invoke(dsn,mark_external_dispatched,lease)
    token=provision(dsn,uid,iid)
    inspector=credential(dsn,uid,iid)
    client,gateway=owner_client(dsn,iid,monkeypatch)
    with client:
        assert login(client,"application",token.token).status_code==200
        p=preview(client,"CANCEL_OPERATION",work.operation_id,operation(dsn,work.operation_id)[6])
        result=confirm(client,p)
        assert result.status_code==200,result.text
        assert result.json()["result_status"]=="OUTCOME_UNKNOWN"
        assert not result.json()["operation_stop_confirmed"] and resources(dsn,key)==1
        unsafe=preview(client,"RESUME_OPERATION",work.operation_id,operation(dsn,work.operation_id)[6])
        assert confirm(client,unsafe).status_code==409
        assert resources(dsn,key)==1
        assert login(client,"inspection",inspector.token).status_code==200
        value=monitor(client)
        current,=value["unresolved"]
        assert current["status"]=="OUTCOME_UNKNOWN" and current["reserved_units"]=="1"
        assert any(e["event_type"]=="operation.outcome_unknown.v1" for e in value["recovery"])
        assert "external-worker" not in repr(value)
        invoke(dsn,reconcile_unknown,platform(uid),operation_id=work.operation_id,
               confirmed=False,evidence_ref="private-provider-evidence")
        value=monitor(client)
        assert not value["unresolved"] and resources(dsn,key)==0
        assert any(e["event_type"]=="operation.reconciled.v1" and e["recorded_status"]=="FAILED"
                   for e in value["recovery"])
        assert "private-provider-evidence" not in repr(value)
    assert not gateway.calls


def test_monitor_actual_goal_stage(dsn,monkeypatch):
    # Reuse actual approved Goal/P2 and Procedure/ALIGN-01 test factories.
    from test_mvp03a4_goal_autonomy import closed_goal,stage_actor,OpportunityModel
    from test_phase4_autonomy import ready
    from persona_agent.goal_autonomy import schedule_goal_evaluation,run_one_goal_evaluation
    uid,iid,root=closed_goal(dsn,monkeypatch)
    ready(dsn,uid,iid)
    job=invoke(dsn,schedule_goal_evaluation,stage_actor(uid),iid,1)
    token=credential(dsn,uid,iid)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        before=snapshot(dsn,uid)
        value=monitor(client)
        item,=value["selections"]
        assert item["selection"]=="GOAL_STAGED" and item["goal_id"]==str(root)
        assert item["operation_id"]==str(job.operation_id) and item["operation_status"]=="QUEUED"
        assert item["job_status"]=="STAGED" and item["plan_review_id"] is None
        assert value["polls"][0]["goal_autonomy_polled_at"]
        assert snapshot(dsn,uid)==before
        model=OpportunityModel()
        invoke(dsn,run_one_goal_evaluation,model,worker_id="adm4b-goal")
        assert model.calls==1
        assert monitor(client)["selections"][0]["job_status"]=="NO_PROPOSAL"


def test_monitor_actual_task_selection(dsn,monkeypatch):
    from test_phase4_autonomy import ready,prepare_approval,producer
    from persona_agent.background_autonomy import dispatch_one_background_step
    from persona_agent.procedure_agent_state import authorize_background_agent_step,run_one_agent_step,reconcile_agent_step
    from test_phase4_preparation import _close_fixture_turns,user_actor
    from test_phase3_agent_operations import staged
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,conv,goal,task,run=staged(dsn)
    grant=prepare_approval(dsn,user,instance,conv,run)
    invoke(dsn,authorize_background_agent_step,user_actor(user),grant)
    ready(dsn,user,instance)
    token=credential(dsn,user,instance)
    with client_for(dsn,instance) as client:
        assert login(client,"inspection",token.token).status_code==200
        assert not monitor(client)["selections"]  # approval is not admission
        admitted=invoke(dsn,dispatch_one_background_step,producer(user),instance,1)
        assert admitted.operation_id==grant.operation_id
        value=monitor(client)
        item,=value["selections"]
        assert item["selection"]=="TASK_ADMITTED" and item["task_id"]==str(task)
        assert item["goal_id"]==str(goal) and item["event_id"]==str(admitted.event_id)
        assert value["polls"][0]["autonomous_polled_at"]
        lease=invoke(dsn,run_one_agent_step,worker_id="adm4b-task")
        assert lease.operation_id==grant.operation_id
        invoke(dsn,reconcile_agent_step,platform(user),grant.operation_id)
        assert monitor(client)["selections"][0]["operation_status"]=="COMPLETED"


def test_task_cancel_does_not_cancel_linked_work_or_grant_execution(dsn,monkeypatch):
    from test_phase3_tasks import make_goal,make_task
    uid,iid=seed(dsn)
    token=provision(dsn,uid,iid)
    gid=make_goal(dsn,uid,iid,token.conversation_id)
    tid,created,_=make_task(dsn,uid,iid,token.conversation_id,gid,1)
    client,gateway=owner_client(dsn,iid,monkeypatch)
    with client:
        assert login(client,"application",token.token).status_code==200
        target=client.post(ACTIONS+"/target",json={"kind":"TASK","target_id":str(tid)})
        assert target.status_code==200 and target.json()["status"]=="PLANNED"
        p=preview(client,"CANCEL_TASK",tid,created.version)
        assert "TASK_STATE_ONLY" in p["semantics"]
        result=confirm(client,p)
        assert result.status_code==200,result.text
        assert result.json()["result_status"]=="CANCELLED"
        assert not result.json()["operation_stop_confirmed"] and not result.json()["execution_authorized"]
        assert confirm(client,p).json()["replayed"]
        assert client.post(ACTIONS+"/target",json={"kind":"TASK","target_id":str(tid)}).json()["status"]=="CANCELLED"
    assert not gateway.calls
