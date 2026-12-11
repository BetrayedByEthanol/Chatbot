"""F5c1 authenticated cancellation through real Task/P0 owner transitions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.application_auth import revoke_application_session
from persona_agent.lifecycle import TrustedPlatformActor,SwitchPersonaCommand,switch_persona
from persona_agent.operation_control import (
    CancelOperationCommand,cancel_operation,acknowledge_cancel,complete_operation,
    mark_external_dispatched,reconcile_unknown,
)
from persona_agent.operation_contracts import EffectClass,Status,StaleOperation
from persona_agent.runtime import PermissionDenied
from persona_agent.operational_admin import purge_expired_operational_previews,_digest
from persona_agent.operational_admin_contracts import CHANGE
from persona_agent.application_auth import authenticate_application
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_mvp07a_application import provision,invoke
from test_phase0_operations import isolate_operation_queue,pool,cmd,enqueue,claim,operation,resources,platform
from test_phase3_tasks import make_goal,make_task
from test_p35_f1_inspection import snapshot
from test_p35_f2a_developer_cli import credential


def change(action,target,version):
    return {"action":action,"target_id":str(target),"expected_version":version}


def preview(app,cred,change,request_id=None):
    return invoke(app,cred,"operational_admin_preview",request_id=str(request_id or uuid4()),change=change)


def approve(app,cred,p,**updates):
    return invoke(app,cred,"operational_admin_approve",**{
        "request_id":p["request_id"],"approval_sha256":p["approval_sha256"],**updates})


def receipt(app,cred,p):
    return invoke(app,cred,"operational_admin_receipt",request_id=p["request_id"])


def read(app,cred,kind,target):
    return invoke(app,cred,"operational_admin_read",kind=kind,target_id=str(target))


def test_queued_cancel_is_exact_scoped_and_atomic(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    cred=provision(dsn,uid,iid)
    sibling=provision(dsn,uid,iid)
    stranger=provision(dsn,foreign,other)
    inspector=credential(dsn,uid,iid)
    gateway=FakeGateway()
    app=AuthenticatedTextApplication(dsn,gateway)
    key=pool(dsn)
    op=cmd(iid,key)
    foreign_op=cmd(other,key)
    enqueue(dsn,uid,op)
    enqueue(dsn,foreign,foreign_op)
    before=snapshot(dsn,uid)
    p=preview(app,cred,change("CANCEL_OPERATION",op.operation_id,0))
    assert p["status"]=="PENDING" and p["expected_version_matches"]
    assert snapshot(dsn,uid)==before
    assert receipt(app,cred,p)["status"]=="PENDING"
    assert operation(dsn,op.operation_id)[0]=="QUEUED"
    assert approve(app,cred,p,approval_sha256="0"*64)["code"]=="NOT_AUTHORIZED"
    assert approve(app,sibling,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,stranger,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,inspector,p)["code"]=="NOT_AUTHORIZED"
    assert preview(app,cred,change("CANCEL_OPERATION",foreign_op.operation_id,0))["code"]=="NOT_AUTHORIZED"
    assert read(app,cred,"OPERATION",foreign_op.operation_id)["code"]=="NOT_AUTHORIZED"
    assert preview(app,cred,change("CANCEL_OPERATION",op.operation_id,1),p["request_id"])["code"]=="CONFLICT"
    assert preview(app,cred,change("CANCEL_OPERATION",op.operation_id,0),p["request_id"])["approval_sha256"]==p["approval_sha256"]
    identity=call(dsn,authenticate_application,cred.token)
    # The generic owner API is still unavailable to an application actor.
    with pytest.raises(PermissionDenied):
        call(dsn,cancel_operation,identity.actor,CancelOperationCommand(
            operation_id=op.operation_id,expected_version=0,idempotency_key="not-a-grant"))
    result=approve(app,cred,p)
    assert result["result_status"]==result["current_status"]=="CANCELLED"
    assert result["result_version"]==result["current_version"]==1
    assert result["operation_stop_confirmed"] and not result["execution_authorized"]
    assert approve(app,cred,p)["replayed"]
    assert receipt(app,cred,p)==result
    assert operation(dsn,foreign_op.operation_id)[0]=="QUEUED"
    assert resources(dsn,key)==0 and not gateway.calls
    health=invoke(app,cred,"operational_admin_health")
    assert health["operation_counts"]=={"CANCELLED":1}
    assert health["worker_liveness"]=="NOT_PROBED"
    assert health["leases"]=={"live_leases":0,"expired_leases":0}
    assert len(health["registered_conversation_tools"])==2
    assert all(not t["dispatch_authorized"] for t in health["registered_conversation_tools"])
    assert str(foreign_op.operation_id) not in str(health)
    after=snapshot(dsn,uid)
    assert before[:2]==after[:2] and before[3:]==after[3:]
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute("""SELECT e.source_id,e.trust_level,e.payload FROM operational_admin_approvals a
                           JOIN events e ON e.event_id=a.event_id JOIN outbox o ON o.event_id=e.event_id
                           WHERE a.user_id=%s AND a.request_id=%s""",(uid,p["request_id"])).fetchone()
        assert row[0]==f"application-session:{cred.session_id}" and row[1]=="AUTHENTICATED_USER"
        assert row[2]["admin_approval_id"]==p["request_id"]
        assert row[2]["approval_sha256"]==p["approval_sha256"]
        assert conn.execute("SELECT count(*) FROM conversation_turns WHERE user_id=%s",(uid,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM operational_admin_denials WHERE user_id=%s",(uid,)).fetchone()[0]>=4
        with pytest.raises(psycopg.Error):
            conn.execute("UPDATE operational_admin_approvals SET expected_version=8 WHERE user_id=%s",(uid,))
    # Do not leave a runnable test operation for subsequent integration tests.
    call(dsn,cancel_operation,actor(foreign),CancelOperationCommand(
        operation_id=foreign_op.operation_id,expected_version=0,idempotency_key="fixture-cleanup"))


def test_running_cancellation_waits_for_worker_ack_and_preserves_resources(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    key=pool(dsn,capacity=1)
    op=cmd(iid,key)
    enqueue(dsn,uid,op)
    stale=preview(app,cred,change("CANCEL_OPERATION",op.operation_id,0))
    lease=claim(dsn,"f5c1-running")
    assert lease.operation_id==op.operation_id
    assert approve(app,cred,stale)["code"]=="CONFLICT"
    p=preview(app,cred,change("CANCEL_OPERATION",op.operation_id,1))
    result=approve(app,cred,p)
    assert result["result_status"]=="CANCEL_REQUESTED"
    assert not result["operation_stop_confirmed"] and resources(dsn,key)==1
    health=invoke(app,cred,"operational_admin_health")
    assert health["leases"]["live_leases"]==1
    assert health["instance_resource_reservations"]["records"]==[
        {"resource_key":key,"reservations":1,"reserved_units":1}]
    with pytest.raises(StaleOperation):
        call(dsn,complete_operation,lease,result_ref="stale-result")
    call(dsn,acknowledge_cancel,lease)
    replay=approve(app,cred,p)
    assert replay["result_status"]=="CANCEL_REQUESTED" and replay["current_status"]=="CANCELLED"
    assert replay["replayed"] and replay["operation_stop_confirmed"]
    assert resources(dsn,key)==0
    assert approve(app,cred,preview(app,cred,change("CANCEL_OPERATION",op.operation_id,3)))["code"]=="CONFLICT"


def test_external_dispatch_cancellation_quarantines_until_owner_reconciliation(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    key=pool(dsn,capacity=1)
    external=cmd(iid,key,effect=EffectClass.EXTERNAL)
    enqueue(dsn,uid,external)
    lease=claim(dsn,"f5c1-external")
    assert lease.operation_id==external.operation_id
    call(dsn,mark_external_dispatched,lease)
    p=preview(app,cred,change("CANCEL_OPERATION",external.operation_id,2))
    result=approve(app,cred,p)
    assert result["result_status"]=="OUTCOME_UNKNOWN" and not result["operation_stop_confirmed"]
    assert resources(dsn,key)==1
    detail=read(app,cred,"OPERATION",external.operation_id)["target"]
    assert detail["effect_status"]=="UNKNOWN" and detail["has_error"]
    assert "last_error" not in detail and "result_ref" not in detail
    assert approve(app,cred,preview(app,cred,change("CANCEL_OPERATION",external.operation_id,3)))["code"]=="CONFLICT"
    assert claim(dsn,"no-retry") is None
    call(dsn,reconcile_unknown,platform(uid),operation_id=external.operation_id,
         confirmed=True,evidence_ref="provider://fixture-verified")
    assert resources(dsn,key)==0
    replay=approve(app,cred,p)
    assert replay["result_status"]=="OUTCOME_UNKNOWN" and replay["current_status"]=="COMPLETED"
    assert not replay["operation_stop_confirmed"]


def test_task_cancel_does_not_change_goal_or_fabricate_conversation_evidence(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    gid=make_goal(dsn,uid,iid,cred.conversation_id)
    tid,created,_=make_task(dsn,uid,iid,cred.conversation_id,gid,1)
    with psycopg.connect(dsn,autocommit=True) as conn:
        before_goal=conn.execute("SELECT status,version FROM goal_records WHERE goal_id=%s",(gid,)).fetchone()
        before_turns=conn.execute("SELECT count(*) FROM conversation_turns WHERE user_id=%s",(uid,)).fetchone()
    p=preview(app,cred,change("CANCEL_TASK",tid,created.version))
    assert "TASK_STATE_ONLY" in p["semantics"]
    result=approve(app,cred,p)
    assert result["result_status"]=="CANCELLED" and result["result_version"]==created.version+1
    assert not result["operation_stop_confirmed"]
    detail=read(app,cred,"TASK",tid)
    assert detail["target"]["status"]=="CANCELLED"
    assert "action_description" not in detail["target"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status,version FROM goal_records WHERE goal_id=%s",(gid,)).fetchone()==before_goal
        assert conn.execute("SELECT count(*) FROM conversation_turns WHERE user_id=%s",(uid,)).fetchone()==before_turns
        event=conn.execute("SELECT event_type,trust_level,payload FROM events WHERE event_id=%s",
                           (result["event_id"],)).fetchone()
        assert event[:2]==("goal.task.admin.cancelled.v1","AUTHENTICATED_USER")
        assert "source_turn_id" not in event[2] and event[2]["admin_approval_id"]==p["request_id"]


def test_receipt_failure_rolls_back_owner_and_parallel_approval_converges(dsn,monkeypatch):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    op=cmd(iid,pool(dsn))
    enqueue(dsn,uid,op)
    p=preview(app,cred,change("CANCEL_OPERATION",op.operation_id,0))
    def failure(*args,**kwargs):
        raise RuntimeError("synthetic receipt projection failure")
    with monkeypatch.context() as m:
        m.setattr("persona_agent.operational_admin._receipt",failure)
        assert approve(app,cred,p)["code"]=="INTERNAL_ERROR"
    assert operation(dsn,op.operation_id)[0]=="QUEUED"
    assert receipt(app,cred,p)["status"]=="PENDING"
    barrier=Barrier(2)
    def submit():
        barrier.wait(timeout=10)
        return approve(app,cred,p)
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures=[workers.submit(submit) for _ in range(2)]
        results=[f.result(timeout=30) for f in futures]
    assert sorted(x["replayed"] for x in results)==[False,True]
    assert results[0]["event_id"]==results[1]["event_id"]


def test_expired_preview_and_revoked_selection_cannot_replay(dsn):
    uid,iid,other=seed(dsn,two=True)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    op=cmd(iid,pool(dsn))
    enqueue(dsn,uid,op)
    identity=call(dsn,authenticate_application,cred.token)
    rid=uuid4()
    raw=change("CANCEL_OPERATION",op.operation_id,0)
    digest=_digest(identity,rid,CHANGE.validate_python(raw))
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO operational_admin_approvals(user_id,instance_id,request_id,session_id,
            session_conversation_id,selection_generation,action,target_id,expected_version,approval_sha256,
            created_at,expires_at) VALUES(%s,%s,%s,%s,%s,1,'CANCEL_OPERATION',%s,0,%s,
            clock_timestamp()-interval '30 minutes',clock_timestamp()-interval '15 minutes')""",
            (uid,iid,rid,cred.session_id,cred.conversation_id,op.operation_id,digest))
    p={"request_id":str(rid),"approval_sha256":digest}
    assert receipt(app,cred,p)["status"]=="EXPIRED"
    assert approve(app,cred,p)["code"]=="NOT_AUTHORIZED"
    live=preview(app,cred,raw)
    maint=TrustedPlatformActor(user_id=uid,source_id="operational.admin.maintenance")
    assert call(dsn,purge_expired_operational_previews,maint,iid)==0
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=iid,target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
    assert approve(app,cred,live)["code"]=="NOT_AUTHORIZED"
    other_cred=provision(dsn,uid,other,generation=2)
    assert read(app,other_cred,"OPERATION",op.operation_id)["code"]=="NOT_AUTHORIZED"
    call(dsn,revoke_application_session,TrustedPlatformActor(user_id=uid,source_id="test.operator"),cred.session_id)
    assert call(dsn,purge_expired_operational_previews,maint,iid,limit=1)==1
    assert call(dsn,purge_expired_operational_previews,maint,iid)==0
    # Existing trusted primary-user cancel still works on inactive work.
    assert call(dsn,cancel_operation,actor(uid),CancelOperationCommand(
        operation_id=op.operation_id,expected_version=0,idempotency_key="inactive-cleanup"))==Status.CANCELLED


@pytest.mark.parametrize("extra",[
    {"instance_id":str(uuid4())},{"user_id":str(uuid4())},{"force":True},
    {"worker_id":"fake"},{"claim_generation":1},{"effect_status":"PREPARED"},
])
def test_untrusted_operational_authority_fields_rejected(dsn,extra):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    assert preview(app,cred,{**change("CANCEL_OPERATION",uuid4(),0),**extra})["code"]=="INVALID_REQUEST"


@pytest.mark.parametrize("paginated",[False,True])
def test_health_read_does_not_hold_selection_lock_and_discards_revoked_snapshot(dsn,monkeypatch,paginated):
    uid,iid,other=seed(dsn,two=True)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    from persona_agent import operational_admin
    original=operational_admin._health
    cursor=uuid4() if paginated else None
    def switch_after_read(cur,identity,limit,after_grant=None,after_research_grant=None):
        assert after_grant==cursor
        data=original(cur,identity,limit,after_grant,after_research_grant)
        # Separate connection; must not wait on this read's selection lock.
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("SET lock_timeout='1s'")
            switch_persona(conn,actor(uid),SwitchPersonaCommand(
                expected_instance_id=iid,target_instance_id=other,
                expected_generation=1,idempotency_key=str(uuid4())))
        return data
    monkeypatch.setattr(operational_admin,"_health",switch_after_read)
    fields={"after_grant":str(cursor)} if paginated else {}
    assert invoke(app,cred,"operational_admin_health",**fields)=={"type":"error","code":"NOT_AUTHORIZED"}
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT instance_id,generation FROM persona_selection WHERE user_id=%s",
                            (uid,)).fetchone()==(other,2)
