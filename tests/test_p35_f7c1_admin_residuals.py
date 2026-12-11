"""Exact owner-path metadata configuration and individual grant withdrawal."""
from uuid import UUID,uuid4
import pytest
psycopg=pytest.importorskip("psycopg")

from psycopg.rows import dict_row
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.operation_scheduler import claim_operation
from persona_agent.operation_control import complete_operation
from persona_agent.procedure_agent_state import authorize_agent_step,schedule_agent_step,run_one_agent_step,reconcile_agent_step,_read_authorized_execution
from persona_agent.tool_contracts import PROCEDURE_AGENT_OPERATION,SLOW_TOOL
from test_phase1_conversation import seed,call,FakeGateway
from test_mvp07a_application import provision,invoke
from test_p35_f5c1_operational_admin import change,preview,approve,receipt,read
from test_p35_f1_inspection import snapshot
from test_p35_f2a_developer_cli import credential
from test_phase3_agent_operations import staged,authorization,actor,platform,operation_row
from test_phase0_operations import isolate_operation_queue


def test_label_configuration_exact_scope_version_and_owner_receipt(dsn):
    uid,iid,other=seed(dsn,two=True)
    cred=provision(dsn,uid,iid)
    sibling=provision(dsn,uid,iid)
    inspector=credential(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    before=snapshot(dsn,uid)
    target=read(app,cred,"PERSONA",iid)["target"]
    assert target["version"]==0 and target["label"]=="Helpful"
    assert read(app,cred,"PERSONA",other)["code"]=="NOT_AUTHORIZED"
    assert preview(app,cred,{**change("RENAME_PERSONA",other,0),"new_label":"Wrong"})["code"]=="NOT_AUTHORIZED"
    draft={**change("RENAME_PERSONA",iid,0),"new_label":"  Garden assistant  "}
    p=preview(app,cred,draft)
    assert p["change"]["new_label"]=="Garden assistant" and p["expected_version_matches"]
    assert snapshot(dsn,uid)==before
    assert approve(app,sibling,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,inspector,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,cred,p,approval_sha256="0"*64)["code"]=="NOT_AUTHORIZED"
    assert preview(app,cred,{**draft,"new_label":"Different"},p["request_id"])["code"]=="CONFLICT"
    result=approve(app,cred,p)
    assert result["result_status"]=="CONFIGURED" and result["result_version"]==1
    assert not result["execution_authorized"]
    assert receipt(app,cred,p)==result and approve(app,cred,p)["replayed"]
    assert read(app,cred,"PERSONA",iid)["target"]["label"]=="Garden assistant"
    stale=preview(app,cred,{**draft,"new_label":"Stale"})
    assert not stale["expected_version_matches"]
    assert approve(app,cred,stale)["code"]=="CONFLICT"
    after=snapshot(dsn,uid)
    assert before[0]==after[0] and before[3]==after[3]
    assert after[2][0]==before[2][0]+1 and after[4][0]==before[4][0]+1
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute("""SELECT event_type,source_id,trust_level,payload FROM events JOIN outbox USING(event_id)
                           WHERE event_id=%s""",(result["event_id"],)).fetchone()
        assert row[:3]==("persona.instance.renamed.v1",f"application-session:{cred.session_id}","AUTHENTICATED_USER")
        assert row[3]["admin_approval_id"]==p["request_id"]
        assert row[3]["new_label"]=="Garden assistant"
    health=invoke(app,cred,"operational_admin_health")
    assert health["persona_configuration"]["label"]=="Garden assistant"


def test_revoke_orphan_grant_no_execution_and_new_approval_required(dsn):
    uid,iid,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,uid,iid,conv,run)
    call(dsn,authorize_agent_step,actor(uid),cmd)
    cred=provision(dsn,uid,iid,conversation_id=conv)
    sibling=provision(dsn,uid,iid,conversation_id=conv)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    target=read(app,cred,"PROCEDURE_GRANT",cmd.operation_id)["target"]
    assert target["status"]=="AUTHORIZED" and target["version"]==1
    assert target["operation_status"] is None
    health=invoke(app,cred,"operational_admin_health")
    assert str(cmd.operation_id) in [g["target_id"] for g in health["procedure_grants"]["records"]]
    p=preview(app,cred,change("REVOKE_PROCEDURE_GRANT",cmd.operation_id,1))
    assert approve(app,sibling,p)["code"]=="NOT_AUTHORIZED"
    before=snapshot(dsn,uid)
    result=approve(app,cred,p)
    assert result["result_status"]=="INVALIDATED" and result["result_version"]==2
    assert not result["execution_authorized"] and not result["operation_stop_confirmed"]
    assert receipt(app,cred,p)==result and approve(app,cred,p)["replayed"]
    assert read(app,cred,"PROCEDURE_GRANT",cmd.operation_id)["target"]["withdrawal_request_id"]==p["request_id"]
    assert snapshot(dsn,uid)[0]==before[0]
    with pytest.raises((PermissionDenied,VersionConflict)):
        call(dsn,schedule_agent_step,actor(uid),cmd)
    assert operation_row(dsn,cmd.operation_id) is None
    fresh=authorization(dsn,uid,iid,conv,run)
    assert call(dsn,schedule_agent_step,actor(uid),fresh).status.value=="QUEUED"
    assert call(dsn,run_one_agent_step,worker_id="f7c-grant-fresh").operation_id==fresh.operation_id
    assert operation_row(dsn,fresh.operation_id)[0]=="COMPLETED"
    # Preserve already committed operation results and independent grants.
    late=preview(app,cred,change("REVOKE_PROCEDURE_GRANT",fresh.operation_id,1))
    assert approve(app,cred,late)["code"]=="CONFLICT"


def test_withdraw_claimed_grant_fences_completion_without_claiming_physical_stop(dsn):
    uid,iid,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,uid,iid,conv,run)
    call(dsn,schedule_agent_step,actor(uid),cmd)
    lease=call(dsn,claim_operation,worker_id="f7c-grant-claimed",capabilities=(SLOW_TOOL,),
               operation_types=(PROCEDURE_AGENT_OPERATION,),lease_seconds=120)
    assert lease.operation_id==cmd.operation_id
    cred=provision(dsn,uid,iid,conversation_id=conv)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            _read_authorized_execution(cur,lease)
    p=preview(app,cred,change("REVOKE_PROCEDURE_GRANT",cmd.operation_id,1))
    r=approve(app,cred,p)
    assert r["result_status"]=="INVALIDATED" and not r["operation_stop_confirmed"]
    assert operation_row(dsn,cmd.operation_id)[0]=="RUNNING"
    with pytest.raises(PermissionDenied):
        call(dsn,complete_operation,lease,result_ref="obsolete")
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(PermissionDenied):
            with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
                _read_authorized_execution(cur,lease)
        assert conn.execute("""SELECT count(*) FROM procedure_admin_grant_withdrawals w
            JOIN operational_admin_approvals a USING(user_id,instance_id,request_id,event_id)
            JOIN outbox o USING(event_id) WHERE w.operation_id=%s""",(cmd.operation_id,)).fetchone()==(1,)
    op=read(app,cred,"OPERATION",cmd.operation_id)["target"]
    cancel=approve(app,cred,preview(app,cred,change("CANCEL_OPERATION",cmd.operation_id,op["version"])))
    assert cancel["result_status"]=="CANCEL_REQUESTED"
    from persona_agent.operation_control import acknowledge_cancel
    call(dsn,acknowledge_cancel,lease)
    assert operation_row(dsn,cmd.operation_id)[0]=="CANCELLED"
    assert call(dsn,reconcile_agent_step,platform(uid),cmd.operation_id).resolution=="INVALIDATED"


def test_withdraw_queued_grant_prevents_claim_and_keeps_other_grant_eligible(dsn):
    uid,iid,conv,goal,task,run=staged(dsn)
    command=authorization(dsn,uid,iid,conv,run)
    call(dsn,schedule_agent_step,actor(uid),command)
    cred=provision(dsn,uid,iid,conversation_id=conv)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    p=preview(app,cred,change("REVOKE_PROCEDURE_GRANT",command.operation_id,1))
    assert approve(app,cred,p)["result_status"]=="INVALIDATED"
    assert call(dsn,claim_operation,worker_id="f7c-revoked-queued",capabilities=(SLOW_TOOL,),
               operation_types=(PROCEDURE_AGENT_OPERATION,)) is None
    target=read(app,cred,"OPERATION",command.operation_id)["target"]
    assert approve(app,cred,preview(app,cred,change("CANCEL_OPERATION",command.operation_id,
        target["version"])))["result_status"]=="CANCELLED"
    fresh=authorization(dsn,uid,iid,conv,run)
    assert call(dsn,schedule_agent_step,actor(uid),fresh).status.value=="QUEUED"
    assert call(dsn,run_one_agent_step,worker_id="f7c-next-grant").operation_id==fresh.operation_id
