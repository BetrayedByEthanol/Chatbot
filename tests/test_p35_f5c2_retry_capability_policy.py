"""F5c2 regression: exact policy and readmission controls, real P0 owner fences."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.capability_policy import capability_id,MANAGED_CAPABILITIES,CapabilityRestricted
from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
from persona_agent.operation_control import (
    complete_operation,reap_stale_operations,resume_suspended,
)
from persona_agent.operation_contracts import EffectClass,StaleOperation
from persona_agent.runtime import PermissionDenied
from persona_agent.tool_contracts import TIME_TOOL,SLOW_TOOL,PROCEDURE_AGENT_OPERATION,SlowTextToolCommand
from persona_agent.tool_gateway import respond_with_time,schedule_text_analysis,run_one_text_tool
from persona_agent.external_research_contracts import RESEARCH_OPERATION,SYNTHESIS_OPERATION
from persona_agent.procedure_agent_state import schedule_agent_step,run_one_agent_step
from persona_agent.external_research import request_external_research,run_one_external_research
from persona_agent.research_synthesis import request_research_synthesis,run_one_research_synthesis
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_mvp07a_application import provision,invoke
from test_p35_f5c1_operational_admin import change,preview,approve,receipt,read
from test_phase0_operations import isolate_operation_queue,pool,cmd,enqueue,claim,operation,resources
from test_phase1_tools import incoming,configure_tool_pool
from test_p35_f2a_developer_cli import credential


def set_policy(app,cred,name,enabled,version):
    p=preview(app,cred,change("ENABLE_CAPABILITY" if enabled else "DISABLE_CAPABILITY",
                               capability_id(name),version))
    return approve(app,cred,p)


def policy(app,cred,name):
    return read(app,cred,"CAPABILITY",capability_id(name))["target"]


def test_exact_policy_approval_and_scope_isolation(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    cred=provision(dsn,uid,iid)
    sibling=provision(dsn,uid,iid)
    stranger=provision(dsn,foreign,other)
    inspector=credential(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    assert policy(app,cred,TIME_TOOL)["version"]==0
    p=preview(app,cred,change("DISABLE_CAPABILITY",capability_id(TIME_TOOL),0))
    assert p["status"]=="PENDING" and p["expected_version_matches"]
    assert policy(app,cred,TIME_TOOL)["status"]=="ENABLED"
    for wrong in (sibling,stranger,inspector):
        assert approve(app,wrong,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,cred,p,approval_sha256="0"*64)["code"]=="NOT_AUTHORIZED"
    result=approve(app,cred,p)
    assert result["result_status"]=="DISABLED" and result["result_version"]==1
    assert not result["execution_authorized"]
    assert approve(app,cred,p)["replayed"]
    assert receipt(app,cred,p)==result
    assert policy(app,stranger,TIME_TOOL)["status"]=="ENABLED"
    assert set_policy(app,cred,TIME_TOOL,True,0)["code"]=="CONFLICT"
    assert set_policy(app,cred,TIME_TOOL,True,1)["result_version"]==2
    replay=approve(app,cred,p)
    assert replay["result_status"]=="DISABLED" and replay["current_status"]=="ENABLED"
    health=invoke(app,cred,"operational_admin_health")
    assert {v["capability"] for v in health["managed_capability_policy"]}==set(MANAGED_CAPABILITIES)
    assert all(not v["dispatch_authorized"] for v in health["managed_capability_policy"])
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM operational_admin_approvals a
            JOIN events e ON e.event_id=a.event_id JOIN outbox o ON o.event_id=e.event_id
            WHERE a.user_id=%s AND e.event_type='capability.policy.changed.v1'
              AND e.trust_level='AUTHENTICATED_USER'""",(uid,)).fetchone()==(2,)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(uid,)).fetchone()==(0,)


def test_clock_restriction_is_enforced_without_model_or_operation(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    assert set_policy(app,cred,TIME_TOOL,False,0)["result_status"]=="DISABLED"
    turn=incoming(dsn,uid,iid,"What time is it?")
    with pytest.raises(PermissionDenied):
        call(dsn,respond_with_time,actor(uid),turn.turn_id)
    assert set_policy(app,cred,TIME_TOOL,True,1)["result_status"]=="ENABLED"
    reply=call(dsn,respond_with_time,actor(uid),turn.turn_id)
    assert reply.model_id==TIME_TOOL


def test_retired_queue_revision_never_revives_on_enable(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    configure_tool_pool(dsn)
    turn=incoming(dsn,uid,iid)
    tool=call(dsn,schedule_text_analysis,actor(uid),SlowTextToolCommand(turn_id=turn.turn_id))
    assert set_policy(app,cred,SLOW_TOOL,False,0)["result_status"]=="DISABLED"
    denied=incoming(dsn,uid,iid)
    with pytest.raises(PermissionDenied):
        call(dsn,schedule_text_analysis,actor(uid),SlowTextToolCommand(turn_id=denied.turn_id))
    assert set_policy(app,cred,SLOW_TOOL,True,1)["result_status"]=="ENABLED"
    def forbidden(*args):
        pytest.fail("old capability revision must not dispatch")
    assert call(dsn,run_one_text_tool,worker_id="retired",executor=forbidden) is None
    assert call(dsn,reap_stale_operations)>=1
    assert operation(dsn,tool.operation_id)[0]=="BLOCKED"
    fresh=call(dsn,schedule_text_analysis,actor(uid),SlowTextToolCommand(turn_id=denied.turn_id))
    assert call(dsn,run_one_text_tool,worker_id="fresh").operation_id==fresh.operation_id
    assert operation(dsn,fresh.operation_id)[0]=="COMPLETED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT capability_policy_revision FROM operations WHERE operation_id=%s",
                            (fresh.operation_id,)).fetchone()==(2,)


def test_policy_revoked_during_execution_prevents_completion_and_releases_resources(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    configure_tool_pool(dsn)
    turn=incoming(dsn,uid,iid)
    tool=call(dsn,schedule_text_analysis,actor(uid),SlowTextToolCommand(turn_id=turn.turn_id))
    def execute(text,max_words):
        # The tool must be executing outside all capability/operation locks.
        assert set_policy(app,cred,SLOW_TOOL,False,0)["result_status"]=="DISABLED"
        assert set_policy(app,cred,SLOW_TOOL,True,1)["result_status"]=="ENABLED"
        return "Unpublishable result"
    lease=call(dsn,run_one_text_tool,worker_id="revoked",executor=execute)
    assert lease.operation_id==tool.operation_id
    assert operation(dsn,tool.operation_id)[0]=="BLOCKED"
    assert operation(dsn,tool.operation_id)[-1] is None
    assert resources(dsn,"tool.readonly")==0
    with pytest.raises(StaleOperation):
        call(dsn,complete_operation,lease,result_ref="obsolete")


def test_safe_resume_preserves_attempt_budget_and_generation(dsn):
    uid,iid,other=seed(dsn,two=True)
    key=pool(dsn)
    request=cmd(iid,key,max_attempts=2)
    enqueue(dsn,uid,request)
    first=claim(dsn,"first")
    assert first.operation_id==request.operation_id
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=iid,target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
    assert call(dsn,reap_stale_operations)>=1
    assert operation(dsn,request.operation_id)[0]=="SUSPENDED"
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=other,target_instance_id=iid,expected_generation=2,idempotency_key=str(uuid4())))
    cred=provision(dsn,uid,iid,generation=3)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    version=operation(dsn,request.operation_id)[6]
    p=preview(app,cred,change("RESUME_OPERATION",request.operation_id,version))
    assert operation(dsn,request.operation_id)[0]=="SUSPENDED"
    result=approve(app,cred,p)
    assert result["result_status"]=="QUEUED" and not result["execution_authorized"]
    assert operation(dsn,request.operation_id)[1]==1 and resources(dsn,key)==0
    assert approve(app,cred,p)["replayed"]
    second=claim(dsn,"second")
    assert second.operation_id==request.operation_id
    assert second.selection_generation==3 and second.attempt_count==2
    assert second.claim_generation==first.claim_generation+1
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=iid,target_instance_id=other,expected_generation=3,idempotency_key=str(uuid4())))
    assert call(dsn,reap_stale_operations)>=1
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=other,target_instance_id=iid,expected_generation=4,idempotency_key=str(uuid4())))
    cred=provision(dsn,uid,iid,generation=5)
    p=preview(app,cred,change("RESUME_OPERATION",request.operation_id,operation(dsn,request.operation_id)[6]))
    assert approve(app,cred,p)["code"]=="CONFLICT"
    assert operation(dsn,request.operation_id)[1]==2 and claim(dsn,"third") is None


@pytest.mark.parametrize("effect,capabilities,input_versions",[
    (EffectClass.EXTERNAL,(),{}),
    (EffectClass.READ_ONLY,("unreviewed.capability",),{}),
    (EffectClass.NONE,(),{"persona_instance":0}),
])
def test_admin_resume_rejects_external_capability_and_owner_pinned_work(dsn,effect,capabilities,input_versions):
    uid,iid,other=seed(dsn,two=True)
    request=cmd(iid,pool(dsn),effect=effect,capabilities=capabilities,input_versions=input_versions)
    enqueue(dsn,uid,request)
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=iid,target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
    assert call(dsn,reap_stale_operations)>=1
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=other,target_instance_id=iid,expected_generation=2,idempotency_key=str(uuid4())))
    cred=provision(dsn,uid,iid,generation=3)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    p=preview(app,cred,change("RESUME_OPERATION",request.operation_id,operation(dsn,request.operation_id)[6]))
    assert approve(app,cred,p)["code"]=="CONFLICT"
    assert operation(dsn,request.operation_id)[0]=="SUSPENDED"


def test_procedure_shared_tool_policy_blocks_existing_approved_step(dsn):
    from test_phase3_agent_operations import staged,authorization
    uid,iid,conv,goal,task,run=staged(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    request=authorization(dsn,uid,iid,conv,run)
    call(dsn,schedule_agent_step,actor(uid),request)
    assert set_policy(app,cred,SLOW_TOOL,False,0)["result_status"]=="DISABLED"
    assert policy(app,cred,PROCEDURE_AGENT_OPERATION)["status"]=="ENABLED"
    assert not policy(app,cred,PROCEDURE_AGENT_OPERATION)["effective_enabled"]
    assert set_policy(app,cred,SLOW_TOOL,True,1)["result_status"]=="ENABLED"
    assert policy(app,cred,PROCEDURE_AGENT_OPERATION)["effective_enabled"]
    def forbidden(*args):
        pytest.fail("retired shared tool revision must not dispatch")
    assert call(dsn,run_one_agent_step,worker_id="retired-procedure",executor=forbidden) is None
    assert call(dsn,reap_stale_operations)>=1
    assert operation(dsn,request.operation_id)[0]=="BLOCKED"


def test_research_policy_does_not_replace_exact_owner_approval(dsn):
    from test_external_strategy_research import setup,request,REFERENCE
    uid,iid,conv,goal=setup(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    assert set_policy(app,cred,RESEARCH_OPERATION,False,0)["result_status"]=="DISABLED"
    approved=request(dsn,uid,iid,conv,goal)
    with pytest.raises(PermissionDenied):
        call(dsn,request_external_research,actor(uid),approved)
    assert set_policy(app,cred,RESEARCH_OPERATION,True,1)["result_status"]=="ENABLED"
    unapproved=request(dsn,uid,iid,conv,goal,approved=False)
    with pytest.raises(PermissionDenied):
        call(dsn,request_external_research,actor(uid),unapproved)
    fresh=request(dsn,uid,iid,conv,goal)
    call(dsn,request_external_research,actor(uid),fresh)
    assert call(dsn,run_one_external_research,worker_id="research-enabled",
                provider=lambda _: (REFERENCE,)).operation_id==fresh.research_id
    assert operation(dsn,fresh.research_id)[0]=="COMPLETED"


def test_synthesis_restriction_prevents_provider_and_model_dispatch(dsn):
    from test_research_synthesis import prepared,request,SYNTHESIS_RESOURCE
    from persona_agent.operation_scheduler import configure_resource_pool
    # Preserve the deployment pool configuration for subsequent integration modules.
    with psycopg.connect(dsn,autocommit=True) as conn:
        old=conn.execute("""SELECT capacity_units,p0_reserved_units,active_units,active_non_p0_units
                            FROM execution_resource_pools WHERE resource_key=%s""",
                         (SYNTHESIS_RESOURCE,)).fetchone()
    capacity=max(4,old[0],old[2]+1,old[1]+old[3]+1) if old else 4
    call(dsn,configure_resource_pool,SYNTHESIS_RESOURCE,capacity_units=capacity,
         p0_reserved_units=old[1] if old else 1)
    try:
        uid,iid,conv,goal,parent,pin=prepared(dsn)
        cred=provision(dsn,uid,iid)
        gateway=FakeGateway()
        app=AuthenticatedTextApplication(dsn,gateway)
        command=request(dsn,uid,iid,conv,goal,pin)
        call(dsn,request_research_synthesis,actor(uid),command)
        assert set_policy(app,cred,SYNTHESIS_OPERATION,False,0)["result_status"]=="DISABLED"
        def forbidden(*args):
            pytest.fail("disabled synthesis must never call licensed provider")
        assert call(dsn,run_one_research_synthesis,worker_id="disabled-synthesis",
                    gateway=gateway,provider=forbidden) is None
        assert not gateway.calls
        assert call(dsn,reap_stale_operations)>=1
        assert operation(dsn,command.synthesis_id)[0]=="BLOCKED"
    finally:
        if old:
            call(dsn,configure_resource_pool,SYNTHESIS_RESOURCE,
                 capacity_units=old[0],p0_reserved_units=old[1])


def test_retry_wait_and_unknown_outcome_are_not_generic_resume_targets(dsn):
    from persona_agent.operation_control import fail_operation,mark_external_dispatched,reconcile_unknown
    from test_phase0_operations import platform
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    key=pool(dsn,capacity=2)
    retry=cmd(iid,key)
    enqueue(dsn,uid,retry)
    lease=claim(dsn,"retry-owner")
    assert lease.operation_id==retry.operation_id
    call(dsn,fail_operation,lease,reason="transient",delay_seconds=3600)
    p=preview(app,cred,change("RESUME_OPERATION",retry.operation_id,operation(dsn,retry.operation_id)[6]))
    assert approve(app,cred,p)["code"]=="CONFLICT"
    assert operation(dsn,retry.operation_id)[0]=="RETRY_WAIT"
    external=cmd(iid,key,effect=EffectClass.EXTERNAL)
    enqueue(dsn,uid,external)
    lease=claim(dsn,"external-owner")
    assert lease.operation_id==external.operation_id
    call(dsn,mark_external_dispatched,lease)
    call(dsn,fail_operation,lease,reason="uncertain provider")
    p=preview(app,cred,change("RESUME_OPERATION",external.operation_id,operation(dsn,external.operation_id)[6]))
    assert approve(app,cred,p)["code"]=="CONFLICT"
    assert operation(dsn,external.operation_id)[0]=="OUTCOME_UNKNOWN"
    assert resources(dsn,key)==1
    call(dsn,reconcile_unknown,platform(uid),operation_id=external.operation_id,
         confirmed=False,evidence_ref="provider://fixture-verified")
    assert resources(dsn,key)==0
    p=preview(app,cred,change("CANCEL_OPERATION",retry.operation_id,operation(dsn,retry.operation_id)[6]))
    assert approve(app,cred,p)["result_status"]=="CANCELLED"
