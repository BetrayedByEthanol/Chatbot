"""F12.3 real Goal/Procedure owner regressions for affected-method evidence."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

import test_phase3_goals as goals
import test_phase3_procedures as procedures
from test_goal_dependency_readiness import version
from test_p3_f87_procedure_semantic_advice import (
    linked,revise,begin,issue,report,assess_command,approve_contribution,
)
from test_p3_f84_contextual_goal_advice import ContextGateway,NeverInfer
from workflow_evidence_helpers import link_memory,invalidate

from persona_agent.goal_contracts import RecordMethodObstacleCommand
from persona_agent.goal_state import record_goal_evidence
from persona_agent.procedure_state import create_personalized_approach
from persona_agent.procedure_contribution import (
    read_procedure_contribution,review_procedure_contribution,
)
from persona_agent.procedure_method_advice import assess_procedure_method
from persona_agent.runtime import PermissionDenied,VersionConflict

call=goals.call
actor=goals.actor


def scope_command(dsn,user,instance,conv,goal,variant,*,revision=2):
    text="Only this approved method has an obstacle; the other method is unaffected."
    source=goals.turn(dsn,user,instance,conv,text)
    return RecordMethodObstacleCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=text,goal_id=goal,expected_goal_version=version(dsn,user,instance,goal),
        evidence_id=uuid4(),variant_id=variant,expected_variant_revision=revision)


def record_scope(dsn,user,instance,conv,goal,variant):
    cmd=goals.authorize(dsn,user,instance,scope_command(dsn,user,instance,conv,goal,variant))
    result=call(dsn,record_goal_evidence,actor(user),cmd)
    assert call(dsn,record_goal_evidence,actor(user),cmd).replayed
    return cmd,result


def renew(dsn,user,instance,conv,variant,*,meal="dinner",digest=None):
    cmd=approve_contribution(dsn,user,instance,conv,variant,meal=meal)
    # Re-approve the exact extended payload, not the legacy challenge.
    cmd=cmd.model_copy(update={"approval_turn_id":None,"obstacle_context_sha256":digest})
    return procedures.approve(dsn,user,instance,cmd)


def two_methods(dsn):
    user,instance,conv,goal,template,a,strategy=linked(dsn)
    revise(dsn,user,instance,conv,a)
    b=procedures.variant_command(dsn,user,instance,conv,template,1,
        goal=goal,strategy=strategy,params={"meal":"breakfast"})
    call(dsn,create_personalized_approach,actor(user),b)
    revise(dsn,user,instance,conv,b.variant_id,meal="supper")
    ar=begin(dsn,user,instance,conv,template,a,2)
    br=begin(dsn,user,instance,conv,template,b.variant_id,2)
    for variant,meal in ((a,"dinner"),(b.variant_id,"supper")):
        call(dsn,review_procedure_contribution,actor(user),
             approve_contribution(dsn,user,instance,conv,variant,meal=meal))
    return user,instance,conv,goal,a,b.variant_id,ar.run_id,br.run_id


@pytest.mark.parametrize("withdraw",["scope-approval","report-source"])
def test_scoped_obstacle_isolates_two_revised_methods_until_scope_is_withdrawn(dsn,withdraw):
    user,instance,conv,goal,a,b,ar,br=two_methods(dsn)
    assert issue(dsn,user,instance,goal,ar) is None
    assert issue(dsn,user,instance,goal,br) is None
    cmd,result=record_scope(dsn,user,instance,conv,goal,a)
    av=call(dsn,read_procedure_contribution,actor(user),instance,a)
    bv=call(dsn,read_procedure_contribution,actor(user),instance,b)
    assert av.state=="REASSESSMENT_REQUIRED" and bv.state=="CURRENT"
    assert [(e.evidence_id,e.scope) for e in av.obstacles]==[(cmd.evidence_id,"AFFECTED_METHOD")]
    assert not bv.obstacles
    assert issue(dsn,user,instance,goal,ar)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert issue(dsn,user,instance,goal,br) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT payload->'affected_method' FROM events WHERE event_id=%s",
                            (result.event_id,)).fetchone()==({"variant_id":str(a),"variant_revision":2},)
    progress=report(dsn,user,instance,conv,goal,"The ingredients are ready.","PROGRESS")
    assert issue(dsn,user,instance,goal,ar)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert issue(dsn,user,instance,goal,br) is None
    with pytest.raises(VersionConflict,match="explicit procedure obstacle"):
        call(dsn,review_procedure_contribution,actor(user),
             approve_contribution(dsn,user,instance,conv,a))
    av=call(dsn,read_procedure_contribution,actor(user),instance,a)
    with psycopg.connect(dsn,autocommit=True) as conn:
        model=ContextGateway(conn,feasible=False)
        advice=assess_procedure_method(conn,actor(user),assess_command(dsn,user,instance,a),model)
        assert advice.obstacle_context_sha256==av.obstacle_context_sha256
        assert {r["evidence_id"] for r in model.data["reports"]}=={str(cmd.evidence_id),str(progress.evidence_id)}
        assert not advice.dispatch_authorized
        model=ContextGateway(conn)
        assess_procedure_method(conn,actor(user),assess_command(dsn,user,instance,b),model)
        assert {r["evidence_id"] for r in model.data["reports"]}=={str(progress.evidence_id)}
    reviewed=renew(dsn,user,instance,conv,a,digest=av.obstacle_context_sha256)
    result=call(dsn,review_procedure_contribution,actor(user),reviewed)
    assert call(dsn,review_procedure_contribution,actor(user),reviewed).replayed
    assert issue(dsn,user,instance,goal,ar) is None
    assert issue(dsn,user,instance,goal,br) is None
    # Change only evidence currentness, not Goal/Task/run versions.
    stale=renew(dsn,user,instance,conv,a,digest=av.obstacle_context_sha256)
    saved=link_memory(dsn,user,instance,conv,
        cmd.approval_turn_id if withdraw=="scope-approval" else cmd.evidence_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert issue(dsn,user,instance,goal,ar)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert issue(dsn,user,instance,goal,br)=="PROCEDURE_CONTRIBUTION_REVIEW"
    bv=call(dsn,read_procedure_contribution,actor(user),instance,b)
    assert bv.obstacles[0].scope=="UNRESOLVED_SCOPE"
    if withdraw=="report-source":
        assert not bv.obstacles[0].source_current and bv.obstacles[0].user_reported_quote is None
    with pytest.raises(VersionConflict,match="obstacle context changed"):
        call(dsn,review_procedure_contribution,actor(user),stale)
    assert call(dsn,assess_procedure_method,actor(user),assess_command(dsn,user,instance,b),
                NeverInfer()).reason_code=="OWNER_STOP"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)


def test_goal_wide_obstacle_and_later_progress_require_explicit_context(dsn):
    user,instance,conv,goal,a,b,ar,br=two_methods(dsn)
    first=report(dsn,user,instance,conv,goal,"The kitchen is unavailable.","OBSTACLE")
    report(dsn,user,instance,conv,goal,"I bought some ingredients.","PROGRESS")
    assert issue(dsn,user,instance,goal,ar)==issue(dsn,user,instance,goal,br)=="PROCEDURE_CONTRIBUTION_REVIEW"
    for variant,meal in ((a,"dinner"),(b,"supper")):
        view=call(dsn,read_procedure_contribution,actor(user),instance,variant)
        assert [(e.evidence_id,e.scope) for e in view.obstacles]==[(first.evidence_id,"GOAL_WIDE")]
        with pytest.raises(VersionConflict,match="explicit procedure obstacle"):
            call(dsn,review_procedure_contribution,actor(user),
                 approve_contribution(dsn,user,instance,conv,variant,meal=meal))
        call(dsn,review_procedure_contribution,actor(user),
             renew(dsn,user,instance,conv,variant,meal=meal,digest=view.obstacle_context_sha256))
    assert issue(dsn,user,instance,goal,ar) is None
    assert issue(dsn,user,instance,goal,br) is None
    report(dsn,user,instance,conv,goal,"The refrigerator also stopped working.","OBSTACLE")
    assert issue(dsn,user,instance,goal,ar)==issue(dsn,user,instance,goal,br)=="PROCEDURE_CONTRIBUTION_REVIEW"


def test_scope_requires_exact_approval_and_rejects_foreign_or_stale_variant(dsn):
    user,instance,conv,goal,a,b,ar,br=two_methods(dsn)
    before=version(dsn,user,instance,goal)
    cmd=scope_command(dsn,user,instance,conv,goal,a)
    with pytest.raises(PermissionDenied):
        call(dsn,record_goal_evidence,actor(user),cmd)
    approved=goals.authorize(dsn,user,instance,cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,record_goal_evidence,actor(user),approved.model_copy(update={"variant_id":b}))
    for changes in ({"variant_id":uuid4()},{"expected_variant_revision":3}):
        wrong=goals.authorize(dsn,user,instance,cmd.model_copy(update={
            **changes,"idempotency_key":uuid4().hex}))
        with pytest.raises(VersionConflict,match="affected method scope or revision"):
            call(dsn,record_goal_evidence,actor(user),wrong)
    assert version(dsn,user,instance,goal)==before
    assert call(dsn,record_goal_evidence,actor(user),approved).entity_id==cmd.evidence_id


def test_obstacle_inventory_bound_abstains_instead_of_truncating(dsn):
    user,instance,conv,goal,a,b,ar,br=two_methods(dsn)
    for i in range(17):
        report(dsn,user,instance,conv,goal,f"Unresolved material obstacle {i}.","OBSTACLE")
    view=call(dsn,read_procedure_contribution,actor(user),instance,a)
    assert not view.obstacle_context_available and view.obstacle_context_sha256 is None
    assert view.state=="REASSESSMENT_REQUIRED"
    assert issue(dsn,user,instance,goal,ar)==issue(dsn,user,instance,goal,br)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert call(dsn,assess_procedure_method,actor(user),assess_command(dsn,user,instance,a),
                NeverInfer()).reason_code=="CONTEXT_BUDGET"

def test_linked_method_retirement_is_negative_even_after_source_withdrawal(dsn):
    user,instance,conv,goal,a,b,ar,br=two_methods(dsn)
    before=call(dsn,read_procedure_contribution,actor(user),instance,a)
    stale=approve_contribution(dsn,user,instance,conv,a)
    draft=approve_contribution(dsn,user,instance,conv,a).model_copy(update={
        "decision":"RETIRE","approval_turn_id":None,
        "selection_id":before.reviewed_selection_id})
    with pytest.raises(PermissionDenied):
        call(dsn,review_procedure_contribution,actor(user),draft)
    negative=procedures.approve(dsn,user,instance,draft)
    retired=call(dsn,review_procedure_contribution,actor(user),negative)
    assert call(dsn,review_procedure_contribution,actor(user),negative).replayed
    view=call(dsn,read_procedure_contribution,actor(user),instance,a)
    assert view.latest_review_id==retired.entity_id and view.latest_decision=="RETIRE"
    assert view.state=="REASSESSMENT_REQUIRED" and not view.dispatch_authorized
    assert issue(dsn,user,instance,goal,ar)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert issue(dsn,user,instance,goal,br) is None
    with pytest.raises(VersionConflict,match="review head changed"):
        call(dsn,review_procedure_contribution,actor(user),stale)
    saved=link_memory(dsn,user,instance,conv,negative.approval_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert issue(dsn,user,instance,goal,ar)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert issue(dsn,user,instance,goal,br) is None
    fresh=call(dsn,review_procedure_contribution,actor(user),
               approve_contribution(dsn,user,instance,conv,a))
    assert fresh.entity_id!=retired.entity_id
    assert issue(dsn,user,instance,goal,ar) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT decision FROM procedure_contribution_reviews WHERE variant_id=%s ORDER BY review_revision",
                            (a,)).fetchall()==[("ACCEPT",),("RETIRE",),("ACCEPT",)]
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)
