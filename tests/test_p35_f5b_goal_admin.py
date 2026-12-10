"""Authenticated administrative Goal approval without synthetic conversation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4,UUID

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.application_auth import revoke_application_session
from persona_agent.lifecycle import TrustedPlatformActor,SwitchPersonaCommand,switch_persona
from persona_agent.goal_alignment import goal_alignment
from persona_agent.goal_outcome import _goal_source_current
from persona_agent.goal_state import list_goals
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_mvp07a_application import provision,invoke
from test_p35_f1_inspection import snapshot
from test_p35_f2a_developer_cli import credential


def create(**updates):
    return {"action":"CREATE_GOAL","goal_id":str(uuid4()),"title":"Improve healthy meals",
            "desired_outcome":"Prepare balanced meals regularly",
            "success_criterion":"Prepare three balanced meals per week","horizon":"MEDIUM",**updates}


def preview(app,cred,change,request_id=None):
    return invoke(app,cred,"goal_admin_preview",request_id=str(request_id or uuid4()),change=change)


def approve(app,cred,p,**updates):
    return invoke(app,cred,"goal_admin_approve",**{
        "request_id":p["request_id"],"approval_sha256":p["approval_sha256"],**updates})


def test_authenticated_creation_approval_replay_and_readback(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    foreign,other=seed(dsn)
    stranger=provision(dsn,foreign,other)
    sibling=provision(dsn,uid,iid)
    inspector=credential(dsn,uid,iid)
    gateway=FakeGateway()
    app=AuthenticatedTextApplication(dsn,gateway)
    before=snapshot(dsn,uid)
    change=create()
    p=preview(app,cred,change)
    assert p["type"]=="goal_admin_preview" and p["status"]=="PENDING"
    assert not p["execution_authorized"]
    assert snapshot(dsn,uid)==before
    assert invoke(app,cred,"goal_admin_list")["records"]==[]
    assert invoke(app,cred,"goal_admin_receipt",request_id=p["request_id"])["status"]=="PENDING"
    assert approve(app,cred,p,approval_sha256="0"*64)["code"]=="NOT_AUTHORIZED"
    assert approve(app,stranger,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,sibling,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,inspector,p)["code"]=="NOT_AUTHORIZED"
    assert preview(app,cred,{**change,"title":"Changed"},p["request_id"])["code"]=="CONFLICT"
    assert preview(app,cred,change,p["request_id"])==p
    receipt=approve(app,cred,p)
    assert receipt["type"]=="goal_admin_receipt" and receipt["goal_version"]==1
    assert receipt["current_status"]=="ACTIVE" and not receipt["execution_authorized"]
    assert receipt["approval_source"]=="AUTHENTICATED_APPLICATION"
    assert approve(app,cred,p)["replayed"]
    assert invoke(app,cred,"goal_admin_receipt",request_id=p["request_id"])==receipt
    detail=invoke(app,cred,"goal_admin_read",goal_id=change["goal_id"])
    assert detail["goal"]["origin_current"] and detail["goal"]["title"]==change["title"]
    assert detail["evidence"]==[]
    assert invoke(app,stranger,"goal_admin_read",goal_id=change["goal_id"])["code"]=="NOT_AUTHORIZED"
    assert invoke(app,sibling,"goal_admin_list")["records"][0]["goal_id"]==change["goal_id"]
    assert not gateway.calls
    assert len(call(dsn,list_goals,actor(uid),iid))==1
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        row=conn.execute("SELECT * FROM goal_records WHERE goal_id=%s",(change["goal_id"],)).fetchone()
        assert row["source_turn_id"] is row["source_conversation_id"] is row["source_quote"] is None
        assert str(row["admin_approval_id"])==p["request_id"]
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            assert _goal_source_current(cur,row)
            assert goal_alignment(cur,uid,iid,UUID(change["goal_id"]))[:2]==("ELIGIBLE","VALIDATED")
        assert conn.execute("SELECT count(*) AS n FROM conversation_turns WHERE user_id=%s",(uid,)).fetchone()["n"]==0
        assert conn.execute("SELECT count(*) AS n FROM conversations WHERE user_id=%s",(uid,)).fetchone()["n"]==0
        assert conn.execute("""SELECT count(*) AS n FROM goal_admin_approvals a JOIN events e ON e.event_id=a.event_id
                            JOIN outbox o ON o.event_id=e.event_id WHERE a.user_id=%s
                            AND e.trust_level='AUTHENTICATED_USER'""",(uid,)).fetchone()["n"]==1
    after=snapshot(dsn,uid)
    assert before[:2]==after[:2] and before[3:]==after[3:]


def test_status_version_parent_and_contribution_gates(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    root=create()
    assert approve(app,cred,preview(app,cred,root))["goal_version"]==1
    child=create(parent_goal_id=root["goal_id"],expected_parent_version=1)
    assert approve(app,cred,preview(app,cred,child))["goal_version"]==1
    with psycopg.connect(dsn,autocommit=True) as conn,conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
        assert goal_alignment(cur,uid,iid,UUID(child["goal_id"]))[:2]==("REVIEW","GOAL_LINEAGE_UNVERIFIED")
    stale=preview(app,cred,{"action":"SET_STATUS","goal_id":root["goal_id"],
                           "expected_goal_version":1,"new_status":"PAUSED"})
    assert approve(app,cred,stale)["code"]=="CONFLICT"
    pause=preview(app,cred,{"action":"SET_STATUS","goal_id":root["goal_id"],
                           "expected_goal_version":2,"new_status":"PAUSED"})
    assert approve(app,cred,pause)["current_status"]=="PAUSED"
    assert approve(app,cred,pause)["replayed"]
    blocked=create(parent_goal_id=root["goal_id"],expected_parent_version=3)
    assert approve(app,cred,preview(app,cred,blocked))["code"]=="CONFLICT"
    resume=preview(app,cred,{"action":"SET_STATUS","goal_id":root["goal_id"],
                            "expected_goal_version":3,"new_status":"ACTIVE"})
    assert approve(app,cred,resume)["current_version"]==4
    assert approve(app,cred,pause)["current_version"]==4
    assert preview(app,cred,{"action":"SET_STATUS","goal_id":root["goal_id"],
                             "expected_goal_version":4,"new_status":"ACHIEVED"})["code"]=="INVALID_REQUEST"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM goal_status_revisions WHERE goal_id=%s
                            AND admin_approval_id IS NOT NULL AND source_turn_id IS NULL""",
                            (root["goal_id"],)).fetchone()==(2,)


def test_revoked_session_cannot_approve_and_committed_origin_survives_revocation(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    root=create()
    assert approve(app,cred,preview(app,cred,root))["goal_version"]==1
    pending=preview(app,cred,create())
    call(dsn,revoke_application_session,TrustedPlatformActor(user_id=uid,source_id="test.operator"),cred.session_id)
    assert approve(app,cred,pending)["code"]=="NOT_AUTHORIZED"
    renewed=provision(dsn,uid,iid)
    assert approve(app,renewed,pending)["code"]=="NOT_AUTHORIZED"
    assert invoke(app,renewed,"goal_admin_read",goal_id=root["goal_id"])["goal"]["origin_current"]
    assert len(invoke(app,renewed,"goal_admin_list")["records"])==1


def test_parallel_confirmation_and_atomic_failure(dsn,monkeypatch):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    p=preview(app,cred,create())
    def fail(*args,**kwargs):
        raise RuntimeError("synthetic receipt projection failure")
    with monkeypatch.context() as m:
        m.setattr("persona_agent.goal_admin._receipt",fail)
        assert approve(app,cred,p)["code"]=="INTERNAL_ERROR"
    assert invoke(app,cred,"goal_admin_list")["records"]==[]
    assert invoke(app,cred,"goal_admin_receipt",request_id=p["request_id"])["status"]=="PENDING"
    barrier=Barrier(2)
    def submit():
        barrier.wait(timeout=10)
        return approve(app,cred,p)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(submit) for _ in range(2)]
        results=[f.result(timeout=30) for f in futures]
    assert sorted(x["replayed"] for x in results)==[False,True]
    assert results[0]["event_id"]==results[1]["event_id"]
    assert len(invoke(app,cred,"goal_admin_list")["records"])==1


@pytest.mark.parametrize("extra",[
    {"instance_id":str(uuid4())},{"user_id":str(uuid4())},{"approval_turn_id":str(uuid4())},
    {"tool_permission":True},{"priority_class":"P0"},{"creation_authority":"TRUSTED_PLATFORM"},
])
def test_untrusted_fields_rejected(dsn,extra):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    assert preview(app,cred,create(**extra))["code"]=="INVALID_REQUEST"


def test_selection_generation_cannot_revive_pending_approval(dsn):
    uid,iid,other=seed(dsn,two=True)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    pending=preview(app,cred,create())
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=iid,target_instance_id=other,
        expected_generation=1,idempotency_key=str(uuid4())))
    assert approve(app,cred,pending)["code"]=="NOT_AUTHORIZED"
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=other,target_instance_id=iid,
        expected_generation=2,idempotency_key=str(uuid4())))
    renewed=provision(dsn,uid,iid,generation=3)
    assert approve(app,cred,pending)["code"]=="NOT_AUTHORIZED"
    assert approve(app,renewed,pending)["code"]=="NOT_AUTHORIZED"
    assert invoke(app,renewed,"goal_admin_list")["records"]==[]


def test_exact_approval_history_is_immutable(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    p=preview(app,cred,create())
    assert approve(app,cred,p)["goal_version"]==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error):
            conn.execute("UPDATE goal_admin_approvals SET command='{}'::jsonb WHERE user_id=%s",(uid,))
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM goal_admin_approvals WHERE user_id=%s",(uid,))
