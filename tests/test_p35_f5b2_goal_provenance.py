"""Administrative priority and inherited Goal provenance through existing owners."""
from datetime import datetime,timedelta,timezone
from uuid import UUID,uuid4
import json

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.application_auth import revoke_application_session
from persona_agent.lifecycle import TrustedPlatformActor
from persona_agent.goal_admin import purge_expired_goal_previews,_digest
from persona_agent.admin_goal_contracts import CHANGE
from persona_agent.goal_arbitration import read_goal_arbitrations,background_resource_preferences
from persona_agent.goal_alignment import goal_alignment
from persona_agent.goal_state import derive_weekly_walking_milestone,record_goal_evidence
from persona_agent.goal_decomposition import propose_derived_subgoal
from persona_agent.goal_semantic_review import review_pending_subgoal
from persona_agent.goal_contracts import RecordGoalEvidenceCommand
from persona_agent.runtime import PermissionDenied
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_mvp07a_application import provision,invoke
from test_p35_f5b_goal_admin import create,preview,approve
from test_p35_f1_inspection import snapshot
from test_goal_arbitration import arbitration_command,record
from test_phase3_goals import (derived_walking_cmd,goal_decomposer,generalized_command,
    goal_evaluator,semantic_reviewer,semantic_command,semantic_finding,FakeSemanticGateway)
from test_p2f16_integrated_cognition import incoming,review,findings


def root(app,cred,**fields):
    change=create(**fields)
    p=preview(app,cred,change)
    assert approve(app,cred,p)["goal_version"]==1
    return UUID(change["goal_id"]),p


def decision(a,b,*,kind="RESOURCE",preferred=None,revision=0,action="PREFER",**kwargs):
    return {"action":"SET_ARBITRATION","goal_id":str(a),"other_goal_id":str(b),
            "expected_goal_version":1,"expected_other_goal_version":1,
            "conflict_kind":kind,"decision":action,
            "preferred_goal_id":str(preferred) if preferred is not None else None,
            "expected_revision":revision,**kwargs}


def commit(app,cred,change):
    return approve(app,cred,preview(app,cred,change))


def states(app,cred):
    result=invoke(app,cred,"goal_admin_arbitrations")
    assert result["type"]=="goal_admin_arbitrations"
    return {entry["conflict_kind"]:entry for entry in result["entries"]}


def test_admin_arbitration_uses_same_head_and_effective_projection(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    sibling=provision(dsn,uid,iid)
    gateway=FakeGateway()
    app=AuthenticatedTextApplication(dsn,gateway)
    a,_=root(app,cred)
    b,_=root(app,cred)
    c,_=root(app,cred)
    before=snapshot(dsn,uid)
    pending=preview(app,cred,decision(b,a,preferred=b))
    assert not states(app,cred)
    assert approve(app,sibling,pending)["code"]=="NOT_AUTHORIZED"
    assert approve(app,cred,pending,approval_sha256="0"*64)["code"]=="NOT_AUTHORIZED"
    first=approve(app,cred,pending)
    assert first["arbitration_revision"]==first["current_revision"]==1
    assert approve(app,cred,pending)["replayed"]
    entry,=call(dsn,read_goal_arbitrations,actor(uid),iid).entries
    assert entry.preferred_goal_id==b and entry.state=="PREFERENCE_CURRENT"
    assert not entry.exclusive and not entry.dispatch_authorized
    assert states(app,cred)["RESOURCE"]["preferred_goal_id"]==str(b)
    # Conflict blocks the preference without modifying either Goal.
    assert commit(app,cred,decision(a,b,kind="OUTCOME",action="REVIEW_REQUIRED"))["arbitration_revision"]==1
    assert states(app,cred)["RESOURCE"]["state"]=="CONFLICT_REVIEW"
    assert commit(app,cred,decision(a,b,kind="OUTCOME",action="RESOLVED",revision=1))["arbitration_revision"]==2
    assert states(app,cred)["RESOURCE"]["state"]=="PREFERENCE_CURRENT"
    assert commit(app,cred,decision(b,a,preferred=a))["code"]=="CONFLICT"
    assert commit(app,cred,decision(c,b,preferred=c))["arbitration_revision"]==1
    assert commit(app,cred,decision(a,c,preferred=a))["code"]=="CONFLICT"
    assert not gateway.calls
    after=snapshot(dsn,uid)
    assert before[:2]==after[:2] and before[3:]==after[3:]
    with psycopg.connect(dsn,autocommit=True) as conn,conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
        preferred,other=background_resource_preferences(cur,uid,iid)
        assert set(zip(preferred,other))=={(b,a),(c,b)}
        cur.execute("""SELECT admin_approval_id,source_turn_id,approval_turn_id FROM goal_arbitrations
                       WHERE arbitration_id=%s""",(first["arbitration_id"],))
        row=cur.fetchone()
        assert str(row["admin_approval_id"])==pending["request_id"]
        assert row["source_turn_id"] is row["approval_turn_id"] is None
    # A legacy conversational approval may supersede the same head. The
    # original administrative receipt remains historical, not reactivated.
    legacy=record(dsn,uid,iid,arbitration_command(dsn,uid,iid,cred.conversation_id,a,b,
        decision="PREFER",preferred=a,revision=1))
    assert str(legacy.entity_id)==first["arbitration_id"]
    replay=approve(app,cred,pending)
    assert replay["arbitration_revision"]==1 and replay["current_revision"]==2
    newer=commit(app,cred,decision(a,b,preferred=b,revision=2))
    assert newer["arbitration_revision"]==3
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM goal_admin_denials WHERE user_id=%s
                             AND reason IN ('VERSION_CONFLICT','NOT_AUTHORIZED')""",(uid,)).fetchone()[0]>=4


def test_preference_expiry_deadline_and_abandonment(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    a,_=root(app,cred,target_at=(datetime.now(timezone.utc)+timedelta(days=2)).isoformat())
    b,_=root(app,cred)
    past=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
    assert commit(app,cred,decision(a,b,preferred=a,expires_at=past))["code"]=="CONFLICT"
    assert commit(app,cred,decision(a,b,preferred=a))["arbitration_revision"]==1
    assert states(app,cred)["RESOURCE"]["state"]=="DEADLINE_REVIEW"
    assert commit(app,cred,{"action":"SET_STATUS","goal_id":str(a),
                          "expected_goal_version":1,"new_status":"ABANDONED"})["current_status"]=="ABANDONED"
    assert states(app,cred)["RESOURCE"]["state"]=="INACTIVE"


@pytest.mark.parametrize("kind",["weekly","count","semantic"])
def test_delegation_inherits_direct_approval_without_new_user_authority(dsn,kind):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    if kind=="weekly":
        gid,p=root(app,cred,title="Walk regularly",desired_outcome="Walk three times per week",
                   success_criterion="Complete three walks per week",horizon="OPEN")
        cmd=derived_walking_cmd(iid,gid,count=1)
        result=call(dsn,derive_weekly_walking_milestone,goal_decomposer(uid),cmd)
        child=cmd.goal_id
        authority="DELEGATED_MILESTONE"
    else:
        gid,p=root(app,cred,title="Read regularly",desired_outcome="Read 3 books per month",
                   success_criterion="Read at least 3 books per month",horizon="MEDIUM")
        kwargs={} if kind=="count" else {"outcome":"Read 15 pages per day","criterion":"Read 15 pages per day"}
        cmd=generalized_command(dsn,iid,gid,**kwargs)
        result=call(dsn,propose_derived_subgoal,goal_evaluator(uid),cmd)
        child=cmd.proposed_goal_id
        if kind=="semantic":
            assert result.status=="PENDING_REVIEW"
            result=call(dsn,review_pending_subgoal,semantic_reviewer(uid),
                        semantic_command(iid,cmd.proposal_id),FakeSemanticGateway(semantic_finding()))
            assert result.decision=="ACCEPTED"
            authority="DELEGATED_REVIEWED"
        else:
            assert result.status=="ACCEPTED"
            authority="DELEGATED_VERIFIED"
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        row=conn.execute("""SELECT g.*,e.payload,e.trust_level FROM goal_records g
                           JOIN events e ON e.event_id=g.created_event_id WHERE g.goal_id=%s""",(child,)).fetchone()
        assert row["creation_authority"]==authority and row["trust_level"]=="TRUSTED_PLATFORM"
        assert row["admin_approval_id"] is None and str(row["inherited_admin_approval_id"])==p["request_id"]
        assert row["source_turn_id"] is row["source_quote"] is row["source_conversation_id"] is None
        assert row["payload"]["user_approved"] is False
        assert row["payload"]["source_turn_id"] is None
        assert row["payload"]["inherited_admin_approval_id"]==p["request_id"]
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            assert goal_alignment(cur,uid,iid,child)[:2]==("ELIGIBLE","VALIDATED")
        assert conn.execute("SELECT count(*) AS n FROM conversation_turns WHERE user_id=%s",(uid,)).fetchone()["n"]==0


def test_session_review_recognizes_exact_direct_goal_origin(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    gid,_=root(app,cred)
    report=incoming(dsn,uid,iid,"I prepared a balanced lunch.")
    accepted=call(dsn,record_goal_evidence,actor(uid),RecordGoalEvidenceCommand(
        instance_id=iid,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=report.conversation_id,evidence_turn_id=report.turn_id,
        evidence_quote="I prepared a balanced lunch.",goal_id=gid,expected_goal_version=1,
        evidence_kind="PROGRESS",evidence_id=uuid4()))
    incoming(dsn,uid,iid,"Continue.",report.conversation_id)
    view=review(dsn,uid,iid,report.conversation_id,1)
    finding,=findings(view,"GOAL_REPORT")
    assert finding.reference_id==accepted.entity_id
    assert finding.state=="APPROVED_GOAL_REPORT" and finding.owner_version==2


def test_expired_preview_cleanup_and_denial_audit_preserve_committed_evidence(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,committed=root(app,cred)
    raw=create()
    change=CHANGE.validate_python(raw)
    rid=uuid4()
    digest=_digest(uid,iid,cred.session_id,1,rid,change)
    # Explicit expired-clock fixture; no mutation of an immutable preview.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO goal_admin_approvals(request_id,user_id,instance_id,session_id,
            session_conversation_id,selection_generation,goal_id,action,command,approval_sha256,created_at,expires_at)
            VALUES(%s,%s,%s,%s,%s,1,%s,'CREATE_GOAL',%s::jsonb,%s,
                   clock_timestamp()-interval '30 minutes',clock_timestamp()-interval '15 minutes')""",
            (rid,uid,iid,cred.session_id,cred.conversation_id,change.goal_id,CHANGE.dump_json(change).decode(),digest))
    p={"request_id":str(rid),"approval_sha256":digest}
    assert invoke(app,cred,"goal_admin_receipt",request_id=str(rid))["status"]=="EXPIRED"
    assert approve(app,cred,p)["code"]=="NOT_AUTHORIZED"
    maint=TrustedPlatformActor(user_id=uid,source_id="goal.admin.maintenance")
    with pytest.raises(PermissionDenied):
        call(dsn,purge_expired_goal_previews,actor(uid),iid)
    assert call(dsn,purge_expired_goal_previews,maint,iid)==0
    call(dsn,revoke_application_session,TrustedPlatformActor(user_id=uid,source_id="test.operator"),cred.session_id)
    assert call(dsn,purge_expired_goal_previews,maint,iid,limit=1)==1
    assert call(dsn,purge_expired_goal_previews,maint,iid)==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_admin_approvals WHERE request_id=%s",
                            (committed["request_id"],)).fetchone()==(1,)
        assert conn.execute("SELECT reason FROM goal_admin_denials WHERE request_id=%s",(rid,)).fetchone()==("NOT_AUTHORIZED",)
    renewed=provision(dsn,uid,iid)
    new=preview(app,renewed,raw,rid)
    assert new["approval_sha256"]!=digest
    assert approve(app,renewed,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,renewed,new)["goal_version"]==1
