"""Real P0/Procedure owner recovery and aggregate deployment health regressions."""
from uuid import UUID,uuid4
from io import StringIO
import json
import pytest
psycopg=pytest.importorskip("psycopg")
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.application_auth import revoke_application_session
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.local_admin_core import UserAdmin,ClientError,GlobalHealthAdmin
from persona_agent.global_health import GlobalHealthAuthority,read_global_health
from persona_agent.global_health_cli import main
from persona_agent.runtime import PermissionDenied
from persona_agent.operation_contracts import EffectClass,Priority
from persona_agent.operation_scheduler import configure_resource_pool,claim_operation
from persona_agent.operation_control import (reap_stale_operations,reap_invalid_background_queue,
    mark_external_dispatched,cancel_operation,CancelOperationCommand,reconcile_unknown,complete_operation)
from persona_agent.procedure_contracts import procedure_approval_phrase
from persona_agent.specialized_retry_contracts import ApplyProcedureRetry
from test_phase4_resumption import _stopped
from test_phase4_preemption import _admitted,_lease,_return
from test_phase4_preparation import call,check
from test_phase1_conversation import seed,actor,FakeGateway
from test_mvp07a_application import provision,invoke,message
from test_phase0_operations import cmd,enqueue,operation,resources,platform

def genuine_turn(app,cred,text):
    reply=message(app,cred,text,key=uuid4().hex)
    assert reply["type"]=="reply",reply
    assert invoke(app,cred,"ack",response_id=reply["response_id"])["type"]=="ack"
    return reply["turn_id"]

@pytest.mark.parametrize("route",["RENEW_SAFE_STOP","REPLACE_BLOCKED"])
def test_authenticated_specialized_retry_requires_exact_new_user_approval(dsn,monkeypatch,route):
    if route=="RENEW_SAFE_STOP":
        uid,iid,task,run,old,ref=_stopped(dsn,monkeypatch)
        expected_status="SUSPENDED"
    else:
        uid,iid,task,run,old=_admitted(dsn,monkeypatch)
        lease=_lease(dsn)
        assert lease.operation_id==old
        _return(dsn,uid,iid)
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE operations SET lease_until=clock_timestamp()-interval '1 second' WHERE operation_id=%s",(old,))
        assert call(dsn,reap_stale_operations)>=1
        assert call(dsn,reap_invalid_background_queue)>=1
        expected_status="BLOCKED"
    conv=check(dsn,"SELECT source_conversation_id FROM procedure_runs WHERE run_id=%s",(run,))[0][0]
    cred=provision(dsn,uid,iid,conversation_id=conv)
    other_cred=provision(dsn,uid,iid,conversation_id=conv)
    wrong_conv=provision(dsn,uid,iid)
    foreign,fid=seed(dsn)
    foreign_cred=provision(dsn,foreign,fid)
    gateway=FakeGateway()
    app=AuthenticatedTextApplication(dsn,gateway)
    evidence=genuine_turn(app,cred,"I authorize restarting this stopped read-only step.")
    quote="I authorize restarting this stopped read-only step"
    payload={"request_id":str(uuid4()),"source_operation_id":str(old),
             "evidence_turn_id":evidence,"evidence_quote":quote}
    for denied in (other_cred,wrong_conv,foreign_cred):
        assert invoke(app,denied,"procedure_retry_preview",**payload)["code"]=="NOT_AUTHORIZED"
    client=UserAdmin(None,cred.token,send=lambda req:invoke(app,cred,req["action"],
        **{k:v for k,v in req.items() if k!="action"})).procedure_retry
    draft=client.prepare(str(old),evidence,quote)
    assert draft["type"]=="procedure_retry_preview",draft
    assert draft["route"]==route and draft["source_status"]==expected_status
    assert draft["command"]["expected_background_epoch"]==3
    assert not draft["execution_authorized"]
    original=draft["command"]
    new=UUID(original["operation_id"])
    before=operation(dsn,old)
    assert before[0]==expected_status
    assert invoke(app,cred,"procedure_retry_apply",command=original)["code"]=="NOT_AUTHORIZED"
    assert invoke(app,cred,"procedure_retry_apply",command={**original,"approval_turn_id":evidence})["code"]=="NOT_AUTHORIZED"
    # A real approval for a tampered command still cannot change the pinned
    # source/owner version. The owner checks the exact source under its lock.
    altered=dict(original)
    if route=="RENEW_SAFE_STOP":
        altered["resume_checkpoint_ref"]+=":wrong"
    else:
        altered["expected_source_version"]+=1
    bad=ApplyProcedureRetry(action="procedure_retry_apply",command=altered).command
    bad_turn=genuine_turn(app,cred,procedure_approval_phrase(bad))
    assert invoke(app,cred,"procedure_retry_apply",command={**altered,"approval_turn_id":bad_turn})["code"]=="CONFLICT"
    assert check(dsn,"SELECT state FROM procedure_agent_operation_authorizations WHERE operation_id=%s",(old,))==[("AUTHORIZED",)]
    approval=genuine_turn(app,cred,draft["approval_phrase"])
    frozen={**original,"approval_turn_id":approval}
    assert invoke(app,other_cred,"procedure_retry_apply",command=frozen)["code"]=="NOT_AUTHORIZED"
    before_calls=len(gateway.calls)
    with pytest.raises(ClientError):
        client.apply(approval)
    receipt=client.apply(approval,confirmed=True)
    assert receipt["type"]=="procedure_retry_receipt",receipt
    assert receipt["operation_id"]==str(new) and not receipt["operation_enqueued_by_request"]
    assert client.apply(approval,confirmed=True)["replayed"]
    assert len(gateway.calls)==before_calls
    assert operation(dsn,old)==before and operation(dsn,new) is None
    assert check(dsn,"SELECT state,approved_background_epoch FROM procedure_agent_operation_authorizations WHERE operation_id=%s",(new,))==[("AUTHORIZED",3)]
    assert check(dsn,"SELECT state FROM procedure_agent_operation_authorizations WHERE operation_id=%s",(old,))==[("INVALIDATED",)]
    client.discard()
    recovered=client.receipt(str(new))
    assert recovered["event_id"]==receipt["event_id"] and recovered["operation_status"] is None
    assert recovered["grant_state"]=="AUTHORIZED"
    assert invoke(app,other_cred,"procedure_retry_receipt",operation_id=str(new))["code"]=="NOT_AUTHORIZED"
    assert invoke(app,foreign_cred,"global_operator_health")["code"]=="INVALID_REQUEST"
    assert check(dsn,"SELECT count(*) FROM outbox WHERE event_id=%s",(UUID(receipt["event_id"]),))==[(1,)]
    assert check(dsn,"SELECT status FROM goal_tasks WHERE task_id=%s",(task,))==[("PLANNED",)]

def test_global_health_distinct_readonly_authority_and_pool_accounting(dsn):
    uid,iid=seed(dsn)
    other,other_iid=seed(dsn)
    prefix="zz-f7c3c-"+uuid4().hex
    key=prefix+"-a"
    second=prefix+"-b"
    for resource in (key,second):
        call(dsn,configure_resource_pool,resource,capacity_units=3,p0_reserved_units=1)
    auth=GlobalHealthAuthority(uuid4())
    for wrong in (actor(uid),LocalConfigurationAuthority(uid,iid,uuid4())):
        with pytest.raises(PermissionDenied):
            call(dsn,read_global_health,wrong)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred=provision(dsn,uid,iid)
    assert invoke(app,cred,"global_operator_health")["code"]=="INVALID_REQUEST"
    # Use a unique operation type so shared integration fixtures cannot be
    # claimed by this test. Clean up the actual claims through P0.
    kind="test.global-health."+uuid4().hex
    high=cmd(other_iid,key,priority=Priority.P0).model_copy(update={"operation_type":kind})
    external=cmd(iid,key,effect=EffectClass.EXTERNAL).model_copy(update={"operation_type":kind})
    enqueue(dsn,other,high)
    enqueue(dsn,uid,external)
    high_lease=call(dsn,claim_operation,worker_id="private-high-"+uuid4().hex,operation_types=(kind,),lease_seconds=120)
    ext_lease=call(dsn,claim_operation,worker_id="private-ext-"+uuid4().hex,operation_types=(kind,),lease_seconds=120)
    assert high_lease.operation_id==high.operation_id and ext_lease.operation_id==external.operation_id
    try:
        page=call(dsn,read_global_health,auth,after=prefix,limit=1)
        assert page["read_only"] and not page["execution_authorized"] and not page["selection_changed"]
        p=page["resource_pools"]["records"][0]
        assert p["resource_key"]==key and p["active_units"]==2 and p["active_non_p0_units"]==1
        assert p["recorded_reserved_units"]==2 and p["free_units"]==1 and p["non_p0_headroom"]==1
        assert p["accounting_matches"] and p["quarantined_units"]==0
        assert page["resource_pools"]["next_after"]==key
        assert call(dsn,read_global_health,auth,after=key,limit=1)["resource_pools"]["records"][0]["resource_key"]==second
        raw=json.dumps(page)
        for private in (uid,iid,other,other_iid,high.operation_id,external.operation_id,high_lease.worker_id,ext_lease.worker_id):
            assert str(private) not in raw
        call(dsn,mark_external_dispatched,ext_lease)
        version=operation(dsn,external.operation_id)[6]
        assert call(dsn,cancel_operation,actor(uid),CancelOperationCommand(operation_id=external.operation_id,
            expected_version=version,idempotency_key=uuid4().hex)).value=="OUTCOME_UNKNOWN"
        call(dsn,complete_operation,high_lease,result_ref="private-fixture-result")
        updated=call(dsn,read_global_health,auth,after=prefix,limit=1)
        r=updated["resource_pools"]["records"][0]
        assert r["active_units"]==r["quarantined_units"]==r["recorded_reserved_units"]==1
        assert r["accounting_matches"] and r["free_units"]==2 and r["non_p0_headroom"]==1
        assert any(s["status"]=="OUTCOME_UNKNOWN" and s["count"]>=1 for s in updated["operation_counts"])
        assert "private-fixture-result" not in json.dumps(updated)
        env={"PERSONA_GLOBAL_HEALTH_DSN":dsn,"PERSONA_GLOBAL_HEALTH_PRINCIPAL_ID":str(auth.principal_id)}
        assert GlobalHealthAdmin(env).read(after=prefix,limit=1)["resource_pools"]["records"][0]==r
        out,err=StringIO(),StringIO()
        assert main(["--after",prefix,"--limit","1"],env=env,stdout=out,stderr=err)==0,err.getvalue()
        assert json.loads(out.getvalue())["resource_pools"]["records"][0]==r
        assert resources(dsn,key)==1
    finally:
        # Never strand the synthetic external reservation for later tests.
        status=operation(dsn,external.operation_id)[0]
        if status=="RUNNING":
            call(dsn,cancel_operation,actor(uid),CancelOperationCommand(operation_id=external.operation_id,
                expected_version=operation(dsn,external.operation_id)[6],idempotency_key=uuid4().hex))
            status=operation(dsn,external.operation_id)[0]
        if status=="OUTCOME_UNKNOWN":
            call(dsn,reconcile_unknown,platform(uid),operation_id=external.operation_id,confirmed=False,
                 evidence_ref="synthetic fixture verified failure")
        elif status=="CANCEL_REQUESTED":
            from persona_agent.operation_control import acknowledge_cancel
            call(dsn,acknowledge_cancel,ext_lease)
        if operation(dsn,high.operation_id)[0]=="RUNNING":
            call(dsn,complete_operation,high_lease,result_ref="fixture cleanup")
    assert resources(dsn,key)==0
