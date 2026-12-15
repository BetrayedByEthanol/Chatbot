"""ADM-4A: real scheduler, resource, lifecycle and budget owner inspection."""
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.inspection import revoke_inspection_session
from persona_agent.operation_contracts import Priority
from persona_agent.operation_control import complete_operation
from persona_agent.operation_scheduler import claim_operation
from persona_agent.lifecycle import (
    PrimaryActivityCommand, SwitchPersonaCommand, record_primary_activity, switch_persona,
)
from persona_agent.conversation_contracts import ModelUnavailable
from persona_agent.runtime_model_routing import RegistryRuntime
from persona_agent.conversation import respond_to_text
from test_admin_turns import client_for
from test_admin_http import login
from test_p35_f1_inspection import operator, snapshot
from test_p35_f2a_developer_cli import credential
from test_p35_f3b_runtime_routing import install_models
from test_p35_f4c_budget_enforcement import configure, reply, turn, rule
from test_phase0_operations import seed, pool, cmd, enqueue, actor, invoke
from test_phase4_preparation import enter, tick, advance_to_readiness
from test_mvp07a_application import provision

PATH="/api/v1/admin/execution"


def read(client,path,body=None):
    response=client.get(PATH+path) if body is None else client.post(PATH+path,json=body)
    assert response.status_code==200,response.text
    return response.json()


def test_real_claim_dependency_and_shared_resource_scope(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    key=pool(dsn,capacity=4,reserve=1)
    typ="test.adm4a."+str(uuid4())
    parent=cmd(iid,key,priority=Priority.P0).model_copy(update={"operation_type":typ})
    child=cmd(iid,key,dependencies=(parent.operation_id,)).model_copy(update={"operation_type":typ})
    sibling=cmd(other,key,units=2).model_copy(update={"operation_type":typ})
    enqueue(dsn,uid,parent)
    enqueue(dsn,uid,child)
    enqueue(dsn,foreign,sibling)
    first=invoke(dsn,claim_operation,worker_id="private-worker-id",operation_types=(typ,),lease_seconds=120)
    assert first.operation_id==parent.operation_id
    second=invoke(dsn,claim_operation,worker_id="foreign-worker-id",operation_types=(typ,),lease_seconds=120)
    assert second.operation_id==sibling.operation_id
    token=credential(dsn,uid,iid)
    app_token=provision(dsn,uid,iid)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert client.get(PATH+"/overview").status_code==401
        assert login(client,"application",app_token.token).status_code==200
        assert client.get(PATH+"/overview").status_code==403
        assert login(client,"inspection",token.token).status_code==200
        page=read(client,"/queue",{})
        assert {o["operation_id"] for o in page["operations"]}=={str(parent.operation_id),str(child.operation_id)}
        assert not read(client,"/queue",{"history":True})["operations"]
        running=read(client,"/operations/"+str(parent.operation_id))
        assert running["operation"]["status"]=="RUNNING"
        assert running["operation"]["priority_class"]=="P0"
        assert running["operation"]["claim_generation"]=="1"
        assert running["resources"]==[{"resource_key":key,"requested_units":1,"reserved_units":1,
            "claim_generation":"1","capacity_units":4,"p0_reserved_units":1}]
        claim,=[e for e in running["events"] if e["event_type"]=="operation.claimed.v1"]
        assert claim["attempt_count"]=="1" and claim["claim_generation"]=="1"
        assert [int(e["stream_sequence"]) for e in running["events"]]==sorted(
            int(e["stream_sequence"]) for e in running["events"])
        blocked=read(client,"/operations/"+str(child.operation_id))
        assert blocked["dependencies"]==[{"depends_on_id":str(parent.operation_id),"status":"RUNNING",
                                           "version":running["operation"]["version"]}]
        assert blocked["resources"][0]["reserved_units"] is None
        overview=read(client,"/overview")
        assert overview["pools"]==[{"resource_key":key,"capacity_units":4,"p0_reserved_units":1,
                                    "instance_reserved_units":"1","instance_non_p0_reserved_units":"0"}]
        for secret in ("private-worker-id","foreign-worker-id",str(sibling.operation_id),str(other),token.token):
            assert secret not in repr(running)+repr(blocked)+repr(page)+repr(overview)
        assert client.get(PATH+"/operations/"+str(sibling.operation_id)).status_code==403
        assert client.post(PATH+"/queue",json={"instance_id":str(other)}).status_code==422
        assert client.post(PATH+"/queue",json={"history":"true"}).status_code==422
        assert client.post(PATH+"/queue",json={},headers={"Origin":"http://evil.test"}).status_code==403
        assert snapshot(dsn,uid)==before
        invoke(dsn,complete_operation,first,result_ref="private-result-ref")
        history=read(client,"/queue",{"history":True})
        assert [o["operation_id"] for o in history["operations"]]==[str(parent.operation_id)]
        done=read(client,"/operations/"+str(parent.operation_id))
        assert done["operation"]["has_result"] and done["resources"][0]["reserved_units"] is None
        assert "private-result-ref" not in repr(done)
        assert read(client,"/operations/"+str(child.operation_id))["dependencies"][0]["status"]=="COMPLETED"
        assert read(client,"/overview")["pools"][0]["instance_reserved_units"]=="0"
        invoke(dsn,revoke_inspection_session,operator(uid),token.session_id)
        assert client.get(PATH+"/overview").status_code==403
        assert client.post(PATH+"/queue",json={}).status_code==403
    invoke(dsn,complete_operation,second,result_ref="foreign-result")
    next_lease=invoke(dsn,claim_operation,worker_id="child-worker",operation_types=(typ,),lease_seconds=120)
    assert next_lease.operation_id==child.operation_id
    invoke(dsn,complete_operation,next_lease,result_ref="child-result")


def test_lifecycle_and_actual_empty_epoch_barrier_no_read_side_effect(dsn):
    uid,iid,other=seed(dsn,two=True)
    token=credential(dsn,uid,iid)
    entered=enter(dsn,uid,iid)
    assert entered.background_epoch==1
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        before=snapshot(dsn,uid)
        value=read(client,"/overview")
        assert value["selection"]["mode"]=="BACKGROUND"
        pending,=value["epochs"]
        assert pending["preparation_stage"]=="SUMMARIZE" and pending["ready_at"] is None
        assert pending["selected_epoch_matches"]
        assert value["transitions"][0]["mode"]=="BACKGROUND"
        assert value["transitions"][0]["reason"]=="EXPLICIT_DEPARTURE"
        empty=read(client,"/alignment",{"epoch":"1"})
        assert not empty["checks"] and not empty["conversations"]
        assert empty["execution_authorized"] is False
        assert client.post(PATH+"/alignment",json={"epoch":"0"}).status_code==422
        assert client.post(PATH+"/alignment",json={"epoch":"9223372036854775808"}).status_code==422
        assert client.post(PATH+"/alignment",json={"epoch":"2"}).status_code==403
        assert snapshot(dsn,uid)==before
        assert tick(dsn,uid,iid).stage=="CRITICAL_PENDING"
        assert tick(dsn,uid,iid).stage=="ALIGNMENT_PENDING"
        assert advance_to_readiness(dsn,uid,iid).stage=="READY"
        ready,=read(client,"/overview")["epochs"]
        assert ready["preparation_stage"]=="READY" and ready["certified_at"] and ready["ready_at"]
        assert ready["checked_tasks"]=="0" and ready["eligible_tasks"]=="0"
        aligned=read(client,"/alignment",{"epoch":"1"})
        assert [s["stage"] for s in aligned["stages"]]==["EVALUATE","CRITICAL_PENDING","ALIGNMENT_PENDING","READY"]
        assert not aligned["execution_authorized"]
        invoke(dsn,record_primary_activity,actor(uid),PrimaryActivityCommand(
            instance_id=iid,expected_generation=1,idempotency_key=str(uuid4())))
        foreground=read(client,"/overview")
        assert foreground["selection"]["mode"]=="FOREGROUND"
        assert not foreground["epochs"][0]["selected_epoch_matches"]
        invoke(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
            expected_instance_id=iid,target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
        inactive=read(client,"/overview")
        assert inactive["selection"]=={"mode":"INACTIVE","generation":None,"background_epoch":None,"presence_revision":None}
        outgoing=next(t for t in inactive["transitions"] if t["mode"]=="INACTIVE")
        assert outgoing["generation"]=="1" and outgoing["background_epoch"] is None
        assert str(other) not in repr(inactive)


def test_scoped_budget_usage_and_actual_denial(dsn,monkeypatch):
    uid,iid,other=seed(dsn,two=True)
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    configure(dsn,uid,iid,rule(metric="REQUESTS",hard_limit=1),
        rule(scope="INSTANCE",target_id=iid,metric="REQUESTS",hard_limit=2),
        rule(scope="INSTANCE",target_id=other,metric="REQUESTS",hard_limit=20))
    payloads=[]
    def transport(req,timeout):
        payloads.append(json.loads(req.data))
        return reply()
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    first=turn(dsn,uid,iid)
    invoke(dsn,respond_to_text,actor(uid),first.turn_id,RegistryRuntime())
    denied_turn=turn(dsn,uid,iid)
    with pytest.raises(ModelUnavailable,match="budget"):
        invoke(dsn,respond_to_text,actor(uid),denied_turn.turn_id,RegistryRuntime())
    token=credential(dsn,uid,iid)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        value=read(client,"/budgets",{})
        assert value["budget_revision"]=="1"
        shared,local=value["windows"]
        assert shared["rule"]["scope"]=="GLOBAL" and not shared["scope_complete"]
        assert shared["hard_remaining"] is None and shared["non_p0_remaining"] is None
        assert local["rule"]["scope"]=="INSTANCE" and local["scope_complete"]
        assert local["totals"]["requests"]=="1" and local["hard_remaining"]=="1"
        assert local["totals"]["input_tokens_reported"]=="10" and local["totals"]["output_tokens_reported"]=="5"
        denied,success=value["dispatches"]
        assert denied["status"]=="REJECTED" and denied["reason"]=="BUDGET"
        assert denied["input_tokens_reported"] is None
        assert success["status"]=="SUCCEEDED" and success["input_tokens_reported"]=="10"
        assert str(other) not in repr(value) and "Explain oak trees." not in repr(value)
        assert read(client,"/budgets",{"offset":16,"expected_revision":"0"})["revision_changed"]
        assert client.post(PATH+"/budgets",json={"offset":16}).status_code==422
        assert snapshot(dsn,uid)==before
    assert len(payloads)==1


def test_queue_keyset_and_stored_task_history(dsn):
    from persona_agent.operation_control import CancelOperationCommand,cancel_operation
    from persona_agent.task_contracts import CancelTaskCommand
    from persona_agent.task_state import cancel_task
    import test_phase3_tasks as tasks
    uid,iid=seed(dsn)
    key=pool(dsn)
    commands=[cmd(iid,key) for _ in range(33)]
    for command in commands:
        enqueue(dsn,uid,command)
    try:
        token=credential(dsn,uid,iid)
        with client_for(dsn,iid) as client:
            assert login(client,"inspection",token.token).status_code==200
            first=read(client,"/queue",{})
            assert len(first["operations"])==32 and first["truncated"]
            second=read(client,"/queue",{"before":first["next_before"]})
            assert len(second["operations"])==1 and not second["truncated"]
            assert {r["operation_id"] for r in first["operations"]+second["operations"]}=={
                str(c.operation_id) for c in commands}
            assert client.post(PATH+"/queue",json={"before":{"at":"2026-01-01T00:00:00","id":str(uuid4())}}).status_code==422
            conv=uuid4()
            goal=tasks.make_goal(dsn,uid,iid,conv)
            task,_,_=tasks.make_task(dsn,uid,iid,conv,goal,1)
            page=read(client,"/queue",{"kind":"TASKS"})
            row,=page["tasks"]
            assert row["task_id"]==str(task) and row["goal_id"]==str(goal)
            assert row["status"]=="PLANNED" and not page["operations"]
            source=tasks.turn(dsn,uid,iid,conv,"Cancel my first task.")
            command=CancelTaskCommand(instance_id=iid,expected_generation=1,idempotency_key=str(uuid4()),
                conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote="Cancel my first task",
                task_id=task,expected_task_version=1)
            invoke(dsn,cancel_task,tasks.actor(uid),tasks.approve(dsn,uid,iid,command))
            assert not read(client,"/queue",{"kind":"TASKS"})["tasks"]
            historical,=read(client,"/queue",{"kind":"TASKS","history":True})["tasks"]
            assert historical["status"]=="CANCELLED" and historical["version"]=="2"
            assert "Prepare lunch" not in repr(historical)
    finally:
        for command in commands:
            invoke(dsn,cancel_operation,actor(uid),CancelOperationCommand(
                operation_id=command.operation_id,expected_version=0,idempotency_key=str(uuid4())))
