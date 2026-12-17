"""PostgreSQL and local socket: lifecycle owner, credential handoff and recovery."""
import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID,uuid4
import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.application_auth import revoke_application_session,authenticate_application
from persona_agent.lifecycle import TrustedPlatformActor,SwitchPersonaCommand,switch_persona
from persona_agent.runtime import PermissionDenied
from persona_agent.local_admin_core import UserAdmin
from persona_agent.operation_control import complete_operation,reap_stale_operations,checkpoint_operation
from persona_agent.operation_contracts import StaleOperation,Policy
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_mvp07a_application import provision,invoke,message
from test_p35_f1_inspection import snapshot
from test_p35_f2a_developer_cli import credential
from test_phase0_operations import isolate_operation_queue,pool,cmd,enqueue,claim,operation,resources
from test_p35_f6a_local_runtime import Running,local_dir


def preview(app,cred,action,target=None,conversation=None,request_id=None):
    state=invoke(app,cred,"lifecycle_list")
    assert state["type"]=="lifecycle_list"
    return invoke(app,cred,"lifecycle_preview",request_id=str(request_id or uuid4()),change={
        "action":action,"target_instance_id":str(target or state["instance_id"]),
        "expected_generation":state["generation"],"expected_presence_revision":state["presence_revision"],
        "expected_mode":state["mode"],"target_conversation_id":str(conversation) if conversation else None})


def approve(app,cred,p,**updates):
    return invoke(app,cred,"lifecycle_approve",**{"request_id":p["request_id"],
        "approval_sha256":p["approval_sha256"],**updates})


def receipt(app,cred,p):
    return invoke(app,cred,"lifecycle_receipt",request_id=p["request_id"])


def test_authenticated_switch_exact_receipt_and_reconnect(dsn,local_dir):
    uid,first,second=seed(dsn,two=True)
    stranger,other=seed(dsn)
    a=provision(dsn,uid,first)
    sibling=provision(dsn,uid,first)
    foreign=provision(dsn,stranger,other)
    inspector=credential(dsn,uid,second)
    gateway=FakeGateway("Local answer")
    app=AuthenticatedTextApplication(dsn,gateway)
    runtime=Running(local_dir,app)
    try:
        # Create actual source conversation before switching away.
        old_reply=message(app,a)
        assert old_reply["type"]=="reply"
        client=UserAdmin(local_dir,a.token).lifecycle
        before=snapshot(dsn,uid)
        state=client.list()
        assert {row["instance_id"] for row in state["records"]}=={str(first),str(second)}
        assert state["instance_id"]==str(first)
        first_page=invoke(app,a,"lifecycle_list",limit=1)
        next_page=invoke(app,a,"lifecycle_list",limit=1,after_instance=first_page["next_after_instance"])
        assert first_page["records"][0]["instance_id"]!=next_page["records"][0]["instance_id"]
        assert next_page["next_after_instance"] is None
        assert snapshot(dsn,uid)==before
        assert preview(app,a,"SWITCH",other)["code"]=="NOT_AUTHORIZED"
        assert preview(app,a,"SWITCH",second,a.conversation_id)["code"]=="NOT_AUTHORIZED"
        p=client.prepare("SWITCH",str(second))
        sibling_preview=preview(app,sibling,"SWITCH",second)
        assert snapshot(dsn,uid)==before
        assert receipt(app,a,p)["status"]=="PENDING"
        assert approve(app,sibling,p)["code"]=="NOT_AUTHORIZED"
        assert approve(app,foreign,p)["code"]=="NOT_AUTHORIZED"
        assert approve(app,inspector,p)["code"]=="NOT_AUTHORIZED"
        assert approve(app,a,p,approval_sha256="0"*64)["code"]=="NOT_AUTHORIZED"
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("""SELECT reason FROM application_lifecycle_denials
                WHERE session_id=%s AND request_id=%s AND action='lifecycle_approve'""",
                (a.session_id,p["request_id"])).fetchall()==[("NOT_AUTHORIZED",)]
        changed=client.approve(confirmed=True)
        result=changed.receipt
        new=changed.credential
        assert new is not None and new.expires_at==a.expires_at
        assert result["generation"]==2 and result["mode"]=="FOREGROUND"
        assert result["instance_id"]==str(second) and result["reconnect_required"]
        assert new.token not in repr(changed)
        assert receipt(app,a,p)==result
        replay=approve(app,a,p)
        assert replay["replayed"] and replay["event_id"]==result["event_id"]
        assert "successor_credential" not in replay
        for action,fields in (("status",{}),("lifecycle_list",{}),("presence",{"idempotency_key":"old"}),
                ("message",{"text":"stale","idempotency_key":"stale"}),
                ("ack",{"response_id":old_reply["response_id"]}),
                ("resume",{"turn_id":old_reply["turn_id"]})):
            assert invoke(app,a,action,**fields)["code"]=="NOT_AUTHORIZED"
        assert receipt(app,sibling,p)["code"]=="NOT_AUTHORIZED"
        assert approve(app,sibling,sibling_preview)["code"]=="NOT_AUTHORIZED"
        assert invoke(app,new,"status")["latest"] is None
        assert invoke(app,new,"resume",turn_id=old_reply["turn_id"])["code"]=="NOT_AUTHORIZED"
        with psycopg.connect(dsn,autocommit=True) as conn:
            saved=conn.execute("""SELECT token_sha256,instance_id,selection_generation,expires_at
                FROM application_sessions WHERE session_id=%s""",(new.session_id,)).fetchone()
            assert saved==(hashlib.sha256(new.token.encode()).hexdigest(),second,2,a.expires_at)
            event=conn.execute("""SELECT event_type,source_id,trust_level,payload
                FROM events JOIN outbox USING(event_id) WHERE event_id=%s""",(result["event_id"],)).fetchone()
            assert event[:3]==("persona.selection.changed.v1",f"application-session:{a.session_id}","AUTHENTICATED_USER")
            assert event[3]["lifecycle_approval_id"]==p["request_id"]
            assert new.token not in repr(event)
        # Switch back to the real earlier conversation, never revive old generation.
        back=preview(app,new,"SWITCH",first,a.conversation_id)
        returned=approve(app,new,back)
        assert returned["generation"]==3
        assert returned["successor_conversation_id"]==str(a.conversation_id)
        final=SimpleNamespace(token=returned["successor_credential"]["token"])
        assert invoke(app,final,"status")["type"]=="status"
        assert invoke(app,a,"status")["code"]=="NOT_AUTHORIZED"
        assert invoke(app,new,"status")["code"]=="NOT_AUTHORIZED"
        assert len(gateway.calls)==1
        continued=message(app,final,text="Hello again",key="new-generation")
        assert continued["type"]=="reply" and len(gateway.calls)==2
    finally:
        runtime.close()


def test_explicit_background_return_and_stale_presence(dsn):
    uid,iid=seed(dsn)
    a=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    stale=preview(app,a,"DEPART")
    assert invoke(app,a,"presence",idempotency_key="new-activity")["type"]=="presence"
    assert approve(app,a,stale)["code"]=="CONFLICT"
    assert receipt(app,a,stale)["status"]=="PENDING"
    p=preview(app,a,"DEPART")
    departure=approve(app,a,p)
    assert departure["mode"]=="BACKGROUND" and departure["generation"]==1
    assert "successor_credential" not in departure
    assert invoke(app,a,"status")["code"]=="NOT_AUTHORIZED"
    assert invoke(app,a,"presence",idempotency_key="not-return")["code"]=="NOT_AUTHORIZED"
    assert invoke(app,a,"lifecycle_list")["mode"]=="BACKGROUND"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT status FROM background_preparation_epochs WHERE user_id=%s
               AND instance_id=%s AND background_epoch=%s""",(uid,iid,departure["background_epoch"])).fetchone()==("PENDING",)
    p2=preview(app,a,"RETURN")
    returned=approve(app,a,p2)
    assert returned["mode"]=="FOREGROUND" and returned["generation"]==1
    assert returned["background_epoch"]==departure["background_epoch"]+1
    assert invoke(app,a,"status")["type"]=="status"
    assert approve(app,a,p)["replayed"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT status FROM background_preparation_epochs WHERE user_id=%s
               AND instance_id=%s AND background_epoch=%s""",(uid,iid,departure["background_epoch"])).fetchone()==("SUPERSEDED",)


def test_switch_failure_atomic_and_concurrent_one_time_credential(dsn,monkeypatch):
    uid,first,second=seed(dsn,two=True)
    a=provision(dsn,uid,first)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    p=preview(app,a,"SWITCH",second)
    before=snapshot(dsn,uid)
    def fail(*args,**kwargs):
        raise RuntimeError("test rollback")
    with monkeypatch.context() as m:
        m.setattr("persona_agent.lifecycle_admin._issue_selection_successor",fail)
        assert approve(app,a,p)["code"]=="INTERNAL_ERROR"
    assert snapshot(dsn,uid)==before
    assert receipt(app,a,p)["status"]=="PENDING"
    barrier=Barrier(2)
    def commit():
        barrier.wait(timeout=5)
        return approve(app,a,p)
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures=[workers.submit(commit) for _ in range(2)]
        results=[f.result(timeout=15) for f in futures]
    assert sorted(result["replayed"] for result in results)==[False,True]
    assert len({result["event_id"] for result in results})==1
    assert sum("successor_credential" in result for result in results)==1
    assert "successor_credential" not in receipt(app,a,p)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM application_sessions WHERE user_id=%s",(uid,)).fetchone()==(2,)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM application_lifecycle_approvals WHERE session_id=%s",(a.session_id,))
    call(dsn,revoke_application_session,TrustedPlatformActor(user_id=uid,source_id="test.operator"),a.session_id)
    assert receipt(app,a,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,a,p)["code"]=="NOT_AUTHORIZED"


def test_application_switch_fences_old_worker_and_recovery(dsn):
    uid,first,second=seed(dsn,two=True)
    a=provision(dsn,uid,first)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    resource=pool(dsn)
    command=cmd(first,resource)
    enqueue(dsn,uid,command)
    lease=claim(dsn)
    assert lease.operation_id==command.operation_id
    identity=call(dsn,authenticate_application,a.token)
    # Public legacy owner still rejects direct application switch.
    with pytest.raises(PermissionDenied):
        call(dsn,switch_persona,identity.actor,SwitchPersonaCommand(expected_instance_id=first,
             target_instance_id=second,expected_generation=1,idempotency_key=str(uuid4())))
    assert approve(app,a,preview(app,a,"SWITCH",second))["generation"]==2
    with pytest.raises(StaleOperation):
        call(dsn,complete_operation,lease,result_ref="obsolete")
    assert call(dsn,reap_stale_operations)>=1
    assert operation(dsn,command.operation_id)[0]=="SUSPENDED"
    assert resources(dsn,resource)==0


def test_return_fences_background_ephemeral_work(dsn):
    uid,iid=seed(dsn)
    a=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    resource=pool(dsn)
    command=cmd(iid,resource,policy=Policy.BACKGROUND_EPHEMERAL)
    enqueue(dsn,uid,command)
    departed=approve(app,a,preview(app,a,"DEPART"))
    lease=claim(dsn)
    assert lease.operation_id==command.operation_id and lease.background_epoch==departed["background_epoch"]
    assert approve(app,a,preview(app,a,"RETURN"))["mode"]=="FOREGROUND"
    with pytest.raises(StaleOperation):
        call(dsn,checkpoint_operation,lease,checkpoint_ref="obsolete")
    assert call(dsn,reap_stale_operations)>=1
    assert operation(dsn,command.operation_id)[0]=="CANCELLED" and resources(dsn,resource)==0


def test_switch_from_background_supersedes_epoch_and_lost_secret_recovers_by_operator(dsn):
    uid,first,second=seed(dsn,two=True)
    a=provision(dsn,uid,first)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    departed=approve(app,a,preview(app,a,"DEPART"))
    p=preview(app,a,"SWITCH",second)
    # Model a disconnected client: the commit succeeds but the first response
    # (including the only new bearer) is lost.
    assert approve(app,a,p)["generation"]==2
    historical=receipt(app,a,p)
    assert historical["status"]=="COMMITTED" and historical["reconnect_required"]
    assert "successor_credential" not in historical
    recovered=provision(dsn,uid,second,generation=2,
                         conversation_id=UUID(historical["successor_conversation_id"]))
    assert invoke(app,recovered,"status")["type"]=="status"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT status FROM background_preparation_epochs WHERE user_id=%s
                   AND instance_id=%s AND background_epoch=%s""",
                   (uid,first,departed["background_epoch"])).fetchone()==("SUPERSEDED",)
    assert invoke(app,a,"lifecycle_list")["code"]=="NOT_AUTHORIZED"
    assert receipt(app,recovered,p)["code"]=="NOT_AUTHORIZED"
    # The lost credential is independently revocable by its public session ID.
    call(dsn,revoke_application_session,TrustedPlatformActor(user_id=uid,source_id="test.operator"),
         UUID(historical["successor_session_id"]))
    assert invoke(app,recovered,"status")["type"]=="status"


def test_background_recovery_is_permanently_lifecycle_only(dsn):
    from persona_agent.application_auth import issue_application_session,issue_lifecycle_recovery_session
    from persona_agent.lifecycle_admin import authenticate_lifecycle_session
    from persona_agent.runtime import StaleSelection
    uid,iid,other=seed(dsn,two=True)
    platform=TrustedPlatformActor(user_id=uid,source_id="test.recovery")
    a=provision(dsn,uid,iid)
    gateway=FakeGateway()
    app=AuthenticatedTextApplication(dsn,gateway)
    with pytest.raises(StaleSelection):
        call(dsn,issue_lifecycle_recovery_session,platform,iid,1)
    assert approve(app,a,preview(app,a,"DEPART"))["mode"]=="BACKGROUND"
    call(dsn,revoke_application_session,platform,a.session_id)
    with pytest.raises(StaleSelection):
        call(dsn,issue_application_session,platform,iid,1)
    for target,generation in ((other,1),(iid,2)):
        with pytest.raises(StaleSelection):
            call(dsn,issue_lifecycle_recovery_session,platform,target,generation)
    recovery=call(dsn,issue_lifecycle_recovery_session,platform,iid,1)
    expired=call(dsn,issue_lifecycle_recovery_session,platform,iid,1)
    revoked=call(dsn,issue_lifecycle_recovery_session,platform,iid,1)
    call(dsn,revoke_application_session,platform,revoked.session_id)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""UPDATE application_sessions SET created_at=clock_timestamp()-interval '2 hours',
            expires_at=clock_timestamp()-interval '1 hour' WHERE session_id=%s""",(expired.session_id,))
        assert authenticate_lifecycle_session(conn,recovery.token).lifecycle_only
        for cred in (expired,revoked):
            with pytest.raises(PermissionDenied):
                authenticate_lifecycle_session(conn,cred.token)
    for cred in (expired,revoked,a):
        assert invoke(app,cred,"lifecycle_list")["code"]=="NOT_AUTHORIZED"
    state=invoke(app,recovery,"lifecycle_list")
    assert state["mode"]=="BACKGROUND"
    assert [row["instance_id"] for row in state["records"]]==[str(iid)]
    assert preview(app,recovery,"SWITCH",other)["code"]=="NOT_AUTHORIZED"
    for action,fields in (("status",{}),("message",{"text":"Denied","idempotency_key":"recovery-denied"}),
                          ("presence",{"idempotency_key":"recovery-presence"})):
        assert invoke(app,recovery,action,**fields)["code"]=="NOT_AUTHORIZED"
    p=preview(app,recovery,"RETURN")
    assert receipt(app,recovery,p)["status"]=="PENDING"
    assert approve(app,recovery,p,approval_sha256="0"*64)["code"]=="NOT_AUTHORIZED"
    result=approve(app,recovery,p)
    assert result["mode"]=="FOREGROUND" and result["generation"]==1
    assert receipt(app,recovery,p)==result
    assert approve(app,recovery,p)["replayed"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(PermissionDenied):
            authenticate_application(conn,recovery.token)
        with pytest.raises(psycopg.Error):
            conn.execute("UPDATE application_sessions SET lifecycle_only=false WHERE session_id=%s",(recovery.session_id,))
    assert invoke(app,recovery,"status")["code"]=="NOT_AUTHORIZED"
    assert message(app,recovery,key="after-return-denied")["code"]=="NOT_AUTHORIZED"
    assert preview(app,recovery,"SWITCH",other)["code"]=="NOT_AUTHORIZED"
    ordinary=call(dsn,issue_application_session,platform,iid,1)
    assert invoke(app,ordinary,"status")["type"]=="status"
    assert not gateway.calls
