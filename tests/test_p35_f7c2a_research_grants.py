"""Real PostgreSQL Goal/P0 grant fences, synthetic provider only."""
import pytest
psycopg=pytest.importorskip("psycopg")
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.runtime import PermissionDenied
from persona_agent.operation_scheduler import enqueue_operation
from persona_agent.external_research import stage_external_research,research_operation,request_external_research,run_one_external_research
from persona_agent.research_synthesis import stage_research_synthesis,synthesis_operation,request_research_synthesis,run_one_research_synthesis
from test_phase3_goals import call,actor
from test_phase1_conversation import FakeGateway
from test_mvp07a_application import provision,invoke
from test_p35_f5c1_operational_admin import change,preview,approve,receipt,read
from test_external_strategy_research import setup,request,REFERENCE,cancel
from test_research_synthesis import prepared,request as synthesis_request,source,Gateway,model_pool,postgres

def client(dsn,user,instance,conv):
    return AuthenticatedTextApplication(dsn,FakeGateway()),provision(dsn,user,instance,conversation_id=conv)

def withdraw(app,cred,kind,target):
    p=preview(app,cred,change("REVOKE_"+kind,target,1))
    assert p["expected_version_matches"] and not p["execution_authorized"]
    result=approve(app,cred,p)
    assert result["result_status"]=="INVALIDATED" and result["result_version"]==2
    assert not result["operation_stop_confirmed"] and not result["execution_authorized"]
    assert approve(app,cred,p)["replayed"]
    assert receipt(app,cred,p)==result
    assert read(app,cred,kind,target)["target"]["status"]=="INVALIDATED"
    return result

@pytest.mark.parametrize("queued",[False,True])
def test_lookup_withdrawal_staged_and_queued(dsn,queued):
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research if queued else stage_external_research,actor(user),cmd)
    app,cred=client(dsn,user,instance,conv)
    other,other_instance,other_conv,other_goal=setup(dsn)
    foreign_app,foreign_cred=client(dsn,other,other_instance,other_conv)
    kind="RESEARCH_GRANT"
    target=read(app,cred,kind,cmd.research_id)["target"]
    assert target["status"]=="AUTHORIZED" and "query" not in target
    assert read(foreign_app,foreign_cred,kind,cmd.research_id)["code"]=="NOT_AUTHORIZED"
    assert preview(foreign_app,foreign_cred,change("REVOKE_"+kind,cmd.research_id,1))["code"]=="NOT_AUTHORIZED"
    assert any(g["target_id"]==str(cmd.research_id) for g in
        invoke(app,cred,"operational_admin_health")["research_grants"]["records"])
    result=withdraw(app,cred,kind,cmd.research_id)
    assert not any(g["target_id"]==str(cmd.research_id) for g in
        invoke(app,cred,"operational_admin_health")["research_grants"]["records"])
    assert approve(app,cred,preview(app,cred,change("REVOKE_"+kind,cmd.research_id,1)))["code"]=="CONFLICT"
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute("""SELECT e.event_type,e.trust_level,e.payload FROM research_admin_grant_withdrawals w
                            JOIN events e ON e.event_id=w.event_id JOIN outbox o ON o.event_id=e.event_id
                            WHERE w.event_id=%s""",(result["event_id"],)).fetchone()
        assert row[:2]==("goal.research.grant_withdrawn.v1","AUTHENTICATED_USER")
        assert row[2]["admin_approval_id"] and row[2]["target_id"]==str(cmd.research_id)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM research_admin_grant_withdrawals WHERE target_id=%s",(cmd.research_id,))
    if queued:
        try:
            assert call(dsn,run_one_external_research,worker_id="revoked-lookup",
                        provider=lambda _:pytest.fail("withdrawn lookup dispatched")) is None
        finally:
            cancel(dsn,user,cmd.research_id)
    else:
        with pytest.raises(PermissionDenied,match="withdrawn"):
            call(dsn,enqueue_operation,actor(user),research_operation(cmd))

def test_lookup_withdrawal_during_provider_cannot_commit(dsn):
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),cmd)
    app,cred=client(dsn,user,instance,conv)
    def provider(_):
        withdraw(app,cred,"RESEARCH_GRANT",cmd.research_id)
        return (REFERENCE,)
    lease=call(dsn,run_one_external_research,worker_id="lookup-withdrawal",provider=provider)
    assert lease.operation_id==cmd.research_id
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status FROM operations WHERE operation_id=%s",(cmd.research_id,)).fetchone()==("FAILED",)
        assert conn.execute("SELECT count(*) FROM external_strategy_research_results WHERE research_id=%s",
                            (cmd.research_id,)).fetchone()==(0,)

def test_synthesis_withdrawal_between_retrieval_and_model_disclosure(dsn,model_pool):
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=synthesis_request(dsn,user,instance,conv,goal,pin)
    call(dsn,request_research_synthesis,actor(user),cmd)
    app,cred=client(dsn,user,instance,conv)
    completed=read(app,cred,"RESEARCH_GRANT",parent.research_id)["target"]
    assert completed["status"]=="COMPLETED"
    p=preview(app,cred,change("REVOKE_RESEARCH_GRANT",parent.research_id,1))
    assert not p["expected_version_matches"] and approve(app,cred,p)["code"]=="CONFLICT"
    target=read(app,cred,"SYNTHESIS_GRANT",cmd.synthesis_id)["target"]
    assert target["status"]=="AUTHORIZED" and "input_payload" not in target
    gateway=Gateway()
    def provider(*_):
        withdraw(app,cred,"SYNTHESIS_GRANT",cmd.synthesis_id)
        return source()
    lease=call(dsn,run_one_research_synthesis,worker_id="synthesis-withdrawal",gateway=gateway,provider=provider)
    assert lease.operation_id==cmd.synthesis_id and gateway.calls==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status FROM operations WHERE operation_id=%s",(cmd.synthesis_id,)).fetchone()==("FAILED",)
        assert conn.execute("SELECT count(*) FROM research_synthesis_results WHERE synthesis_id=%s",
                            (cmd.synthesis_id,)).fetchone()==(0,)
        assert conn.execute("SELECT external_research_result_current(%s,%s,%s,%s)",
                            (user,instance,parent.research_id,pin.claim_generation)).fetchone()==(True,)

def test_synthesis_withdrawal_before_enqueue_and_cursor(dsn,model_pool):
    user,instance,conv,goal,parent,pin=prepared(dsn)
    a=synthesis_request(dsn,user,instance,conv,goal,pin)
    b=synthesis_request(dsn,user,instance,conv,goal,pin)
    for cmd in (a,b):
        call(dsn,stage_research_synthesis,actor(user),cmd)
    app,cred=client(dsn,user,instance,conv)
    first=invoke(app,cred,"operational_admin_health",limit=1)["research_grants"]
    assert first["truncated"] and first["next_after"]["kind"]=="SYNTHESIS_GRANT"
    second=invoke(app,cred,"operational_admin_health",limit=1,
                  after_research_grant=first["next_after"])["research_grants"]
    assert not second["truncated"]
    assert {first["records"][0]["target_id"],second["records"][0]["target_id"]}=={
        str(a.synthesis_id),str(b.synthesis_id)}
    for cmd in (a,b):
        withdraw(app,cred,"SYNTHESIS_GRANT",cmd.synthesis_id)
        with pytest.raises(PermissionDenied,match="withdrawn"):
            call(dsn,enqueue_operation,actor(user),synthesis_operation(cmd))
