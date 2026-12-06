"""P3-F6: Goal/Procedure-owned evidence and explicitly reviewed learning.

No model calls, fabricated completion records or provider network needed.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from uuid import uuid4

import pytest

# CI also collects tests without the optional PostgreSQL driver installed.
# This module imports the database-backed Goal learning owner at collection.
psycopg=pytest.importorskip("psycopg")

from persona_agent.goal_contracts import (
    GoalOutcomeWindow,StrategyEffectivenessView,ReviewGoalLearningCommand,
)
from persona_agent.goal_learning_contracts import LearningRunObservation,LearningOutcomeObservation
from persona_agent.goal_learning import summarize_methods,recommend_learning,read_goal_learning,review_goal_learning
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict


def observation(*,variant,template,revision=1,policy="PARAMETERIZED",cause="METHOD_MISMATCH",
                outcome="USER_REPORTED_FAILURE",state="CURRENT",source=None,support=True):
    return LearningRunObservation(run_id=uuid4(),run_version=2,variant_id=variant,
        variant_revision=revision,current_variant_revision=revision,template_id=template,
        template_version=1,policy=policy,parameter_names=("hostname",) if policy=="PARAMETERIZED" else (),
        evaluation_id=uuid4() if state!="UNEVALUATED" else None,state=state,
        source_turn_id=(source or uuid4()) if state=="CURRENT" else None,
        step_evidence_present=support and state=="CURRENT",
        outcome=outcome if state=="CURRENT" else None,
        failure_cause=cause if state=="CURRENT" and outcome=="USER_REPORTED_FAILURE" else None)


@pytest.mark.parametrize("policy,cause,count,support,expected",[
    ("STABLE","METHOD_MISMATCH",2,True,"DIAGNOSE_STABLE_METHOD"),
    ("PARAMETERIZED","METHOD_MISMATCH",1,True,"DIAGNOSE_METHOD_MISMATCH"),
    ("PARAMETERIZED","METHOD_MISMATCH",2,True,"CONSIDER_PARAMETER_CHANGE"),
    ("PARAMETERIZED","METHOD_MISMATCH",2,False,"DIAGNOSE_METHOD_MISMATCH"),
    ("ADAPTIVE","METHOD_MISMATCH",2,True,"CONSIDER_PRIVATE_VARIANT"),
    ("ADAPTIVE","ENVIRONMENT",2,True,"CHECK_ENVIRONMENT"),
    ("PARAMETERIZED","INCORRECT_INPUT",2,True,"CHECK_INPUTS"),
    ("ADAPTIVE","INVALID_SUCCESS_CRITERIA",2,True,"REVIEW_SUCCESS_CRITERIA"),
    ("ADAPTIVE","UNDETERMINED",2,True,"CLARIFY_CAUSE"),
])
def test_method_review_policy_and_repeated_report_threshold(policy,cause,count,support,expected):
    variant,template=uuid4(),uuid4()
    rows=tuple(observation(variant=variant,template=template,policy=policy,cause=cause,
                           support=support) for _ in range(count))
    method,=summarize_methods(rows)
    assert method.reported_failure_count==count and method.reported_success_count==0
    assert method.repeated_failure_causes==((cause,) if count>=2 else ())
    assert method.next_review==expected and not method.independently_verified_effectiveness


def test_repeated_source_is_not_two_reports_and_mixed_or_unknown_results_block_tuning():
    variant,template,source=uuid4(),uuid4(),uuid4()
    first=observation(variant=variant,template=template,source=source)
    duplicate=observation(variant=variant,template=template,source=source)
    method,=summarize_methods((first,duplicate))
    assert method.repeated_failure_causes==()
    assert method.next_review=="DIAGNOSE_METHOD_MISMATCH"
    second=observation(variant=variant,template=template)
    success=observation(variant=variant,template=template,outcome="USER_REPORTED_SUCCESS")
    method,=summarize_methods((first,second,success))
    assert method.next_review=="MIXED_EXPERIENCE_REVIEW"
    assert method.reported_success_count==1 and method.reported_failure_count==2
    unknown=observation(variant=variant,template=template,outcome="UNKNOWN")
    method,=summarize_methods((first,second,unknown))
    assert method.next_review=="DIAGNOSE_METHOD_MISMATCH" and method.unknown_count==1
    unevaluated=observation(variant=variant,template=template,state="UNEVALUATED")
    method,=summarize_methods((first,second,unevaluated))
    assert method.next_review=="DIAGNOSE_METHOD_MISMATCH"
    stale=observation(variant=variant,template=template,state="STALE")
    method,=summarize_methods((first,second,stale))
    assert method.next_review=="REASSESS_STALE_EVIDENCE"
    historical=observation(variant=variant,template=template,state="HISTORICAL_REVISION")
    newer=observation(variant=variant,template=template,revision=2)
    methods=summarize_methods((first,historical,newer))
    assert len(methods)==2 and all(m.next_review=="DIAGNOSE_METHOD_MISMATCH" for m in methods)


def strategy_review(*,feedback="HELPFUL",barrier="NONE",outcome="MET",action="CONTINUE_OBSERVATION"):
    now=datetime.now(timezone.utc)
    return StrategyEffectivenessView(review_id=uuid4(),selection_id=uuid4(),strategy_id=uuid4(),
        outcome_assessment_id=uuid4(),window=GoalOutcomeWindow(start_at=now-timedelta(seconds=1),end_at=now),
        state="CURRENT",outcome=outcome,outcome_basis="USER_REPORTS",feedback=feedback,
        barrier=barrier,next_review=action)


def test_discomfort_not_overwritten_by_success_and_uncertain_evidence_not_positive():
    good=strategy_review()
    discomfort=strategy_review(feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE",action="REVIEW_ALTERNATIVES")
    assert recommend_learning((good,discomfort),())==("REVIEW_ALTERNATIVES",True)
    assert recommend_learning((good,discomfort),(),stale=True,truncated=True)==("REVIEW_ALTERNATIVES",True)
    assert recommend_learning((good,),(),stale=True)==("REASSESS_EVIDENCE",False)
    assert recommend_learning((good,),(),truncated=True)==("REVIEW_MORE_EVIDENCE",False)
    assert recommend_learning((),())==("COLLECT_EVIDENCE",False)
    assert recommend_learning((good,),())==("CONTINUE_OBSERVATION",False)
    pending=LearningOutcomeObservation(assessment_id=uuid4(),window=good.window,
        state="CURRENT",disposition="NOT_MET",basis="USER_REPORTS")
    assert recommend_learning((good,),(),outcomes=(pending,))==("DIAGNOSE_BARRIERS",False)
    pending=pending.model_copy(update={"disposition":"MET"})
    assert recommend_learning((good,),(),outcomes=(pending,))==("COLLECT_EVIDENCE",False)


@pytest.fixture
def postgres():
    return psycopg


def read(dsn,user,instance,goal,**kwargs):
    from test_phase3_goals import call,actor
    return call(dsn,read_goal_learning,actor(user),instance,goal,**kwargs)


def command(dsn,user,instance,conv,goal,view,*,decision="ACCEPT",**changes):
    from test_phase3_goals import turn
    text="I reviewed these personal outcome observations and the proposed next review."
    src=turn(dsn,user,instance,conv,text)
    fields=dict(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        goal_id=goal,expected_goal_version=view.snapshot.goal_version,
        selection_id=view.snapshot.selection_id,snapshot_sha256=view.snapshot_sha256,
        decision=decision,expected_previous_learning_id=view.latest_learning_id)
    if view.snapshot.coverage is not None:
        fields["review_window"]=view.snapshot.coverage.window
    fields.update(changes)
    return ReviewGoalLearningCommand(**fields)


def setup_review(dsn,*,feedback="HELPFUL",barrier="NONE",disposition="MET"):
    from test_strategy_effectiveness import _setup,_outcome,_review,_accept
    user,instance,conv,goal,first,second,selection,start,_=_setup(dsn)
    window,outcome=_outcome(dsn,user,instance,conv,goal,start,disposition=disposition)
    review=_review(dsn,user,instance,conv,goal,first,selection,window,outcome.entity_id,
                   feedback=feedback,barrier=barrier)
    accepted=_accept(dsn,user,instance,review)
    return user,instance,conv,goal,first,second,selection,window,outcome,review,accepted


def accept(dsn,user,instance,cmd):
    from test_phase3_goals import call,actor,authorize
    return call(dsn,review_goal_learning,actor(user),authorize(dsn,user,instance,cmd))


def test_review_acceptance_is_exact_idempotent_and_does_not_change_domain_state(dsn,postgres):
    from test_phase3_goals import call,actor,authorize,seed
    from persona_agent.goal_state import list_goals
    user,instance,conv,goal,first,second,selection,window,outcome,feedback,review=setup_review(dsn)
    before=call(dsn,list_goals,actor(user),instance)
    view=read(dsn,user,instance,goal)
    assert view.review_state=="UNREVIEWED" and view.snapshot.reviewable
    assert view.snapshot.recommendation=="CONTINUE_OBSERVATION"
    assert view.snapshot.strategy_reviews[0].review_id==review.entity_id
    assert view.snapshot.outcome_observations[0].assessment_id==outcome.entity_id
    assert view.snapshot.outcome_observations[0].strategy_review_id==review.entity_id
    assert view.snapshot.selection_id==selection
    cmd=command(dsn,user,instance,conv,goal,view)
    with pytest.raises(PermissionDenied):
        call(dsn,review_goal_learning,actor(user),cmd)
    approved=authorize(dsn,user,instance,cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,review_goal_learning,actor(user),approved.model_copy(update={"decision":"REJECT"}))
    forged=command(dsn,user,instance,conv,goal,view,snapshot_sha256="0"*64)
    with pytest.raises(VersionConflict,match="learning evidence changed"):
        accept(dsn,user,instance,forged)
    result=call(dsn,review_goal_learning,actor(user),approved)
    assert result.action=="GOAL_LEARNING_REVIEWED" and result.goal_version==view.snapshot.goal_version
    assert call(dsn,review_goal_learning,actor(user),approved).replayed
    with pytest.raises(IdempotencyConflict):
        call(dsn,review_goal_learning,actor(user),approved.model_copy(update={"decision":"REJECT"}))
    after=read(dsn,user,instance,goal)
    assert after.review_state=="ACCEPTED" and after.accepted_recommendation=="CONTINUE_OBSERVATION"
    assert after.latest_learning_id==result.entity_id and after.snapshot_sha256==view.snapshot_sha256
    assert not (after.goal_changed or after.strategy_changed or after.method_changed or after.dispatch_authorized)
    assert call(dsn,list_goals,actor(user),instance)==before
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM goal_learning_reviews WHERE goal_id=%s",(goal,)).fetchone()==(1,)
        assert conn.execute(
            "SELECT count(*) FROM goal_strategy_selections WHERE goal_id=%s",(goal,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE goal_id=%s",(goal,)).fetchone()==(0,)
        assert conn.execute(
            "SELECT snapshot_sha256 FROM goal_learning_reviews WHERE learning_id=%s",
            (result.entity_id,)).fetchone()==(view.snapshot_sha256,)
        with pytest.raises(postgres.Error,match="immutable"):
            conn.execute("DELETE FROM goal_learning_reviews WHERE learning_id=%s",(result.entity_id,))
    # Digest normalization must survive a different PostgreSQL session timezone.
    with postgres.connect(dsn,autocommit=True) as conn:
        conn.execute("SET TIME ZONE 'America/New_York'")
        assert read_goal_learning(conn,actor(user),instance,goal).snapshot_sha256==view.snapshot_sha256
    other,other_instance,_=seed(dsn)
    with pytest.raises(PermissionDenied):
        read(dsn,other,other_instance,goal)


def test_rejection_supersedes_acceptance_and_does_not_remove_adverse_feedback(dsn,postgres):
    user,instance,conv,goal,*_=setup_review(dsn,feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE")
    initial=read(dsn,user,instance,goal)
    assert initial.snapshot.recommendation=="REVIEW_ALTERNATIVES" and initial.snapshot.adverse_feedback_present
    first=accept(dsn,user,instance,command(dsn,user,instance,conv,goal,initial))
    accepted=read(dsn,user,instance,goal)
    stale=command(dsn,user,instance,conv,goal,initial,decision="REJECT")
    with pytest.raises(VersionConflict,match="latest decision"):
        accept(dsn,user,instance,stale)
    second=accept(dsn,user,instance,command(dsn,user,instance,conv,goal,accepted,decision="REJECT"))
    rejected=read(dsn,user,instance,goal)
    assert rejected.review_state=="REJECTED" and rejected.accepted_recommendation is None
    assert rejected.latest_learning_id==second.entity_id
    assert rejected.snapshot.adverse_feedback_present and rejected.snapshot.recommendation=="REVIEW_ALTERNATIVES"
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT learning_id,previous_learning_id,decision FROM goal_learning_reviews
               WHERE goal_id=%s ORDER BY review_revision""",(goal,)).fetchall()==[
                   (first.entity_id,None,"ACCEPT"),(second.entity_id,first.entity_id,"REJECT")]


@pytest.mark.parametrize("disposition,expected",[("NOT_MET","DIAGNOSE_BARRIERS"),
                                                ("MET","COLLECT_EVIDENCE"),("UNKNOWN","COLLECT_EVIDENCE")])
def test_new_outcome_without_strategy_feedback_invalidates_prior_learning(dsn,postgres,disposition,expected):
    from test_strategy_effectiveness import _outcome
    user,instance,conv,goal,first,second,selection,window,*_=setup_review(dsn)
    initial=read(dsn,user,instance,goal)
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,initial))
    _,new=_outcome(dsn,user,instance,conv,goal,window.end_at,disposition=disposition)
    after=read(dsn,user,instance,goal)
    assert after.review_state=="REASSESSMENT_REQUIRED" and after.accepted_recommendation is None
    assert after.snapshot.recommendation==expected
    latest=after.snapshot.outcome_observations[0]
    assert latest.assessment_id==new.entity_id and latest.strategy_review_id is None
    assert latest.disposition==disposition and latest.state=="CURRENT"


def test_current_older_discomfort_is_not_overridden_by_later_positive_window(dsn,postgres):
    from test_strategy_effectiveness import _outcome,_review,_accept
    user,instance,conv,goal,first,second,selection,window,*_=setup_review(
        dsn,feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE")
    next_window,outcome=_outcome(dsn,user,instance,conv,goal,window.end_at)
    _accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,next_window,outcome.entity_id))
    view=read(dsn,user,instance,goal)
    assert len(view.snapshot.strategy_reviews)==2
    assert view.snapshot.strategy_reviews[0].feedback=="HELPFUL"
    assert view.snapshot.adverse_feedback_present and view.snapshot.recommendation=="REVIEW_ALTERNATIVES"


@pytest.mark.parametrize("withdraw",["feedback","learning"])
def test_withdrawal_invalidates_accepted_recommendation_without_erasing_history(dsn,postgres,withdraw):
    from workflow_evidence_helpers import link_memory,invalidate
    from test_phase3_goals import call,actor,authorize
    user,instance,conv,goal,first,second,selection,window,outcome,feedback,review=setup_review(dsn)
    view=read(dsn,user,instance,goal)
    cmd=authorize(dsn,user,instance,command(dsn,user,instance,conv,goal,view))
    result=call(dsn,review_goal_learning,actor(user),cmd)
    target=feedback.evidence_turn_id if withdraw=="feedback" else cmd.approval_turn_id
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,target),"EXPIRE")
    after=read(dsn,user,instance,goal)
    assert after.latest_learning_id==result.entity_id
    assert after.review_state=="REASSESSMENT_REQUIRED" and after.accepted_recommendation is None
    if withdraw=="feedback":
        assert after.snapshot.stale_evidence and not after.snapshot.reviewable
        assert after.snapshot.strategy_reviews[0].feedback=="NOT_REPORTED"
        assert after.snapshot.recommendation=="REASSESS_EVIDENCE"
    else:
        assert after.snapshot.reviewable and after.snapshot_sha256==view.snapshot_sha256
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_learning_reviews WHERE goal_id=%s",(goal,)).fetchone()==(1,)


def test_outcome_correction_requires_new_strategy_review_not_favorable_fallback(dsn,postgres):
    from test_strategy_effectiveness import _outcome
    user,instance,conv,goal,first,second,selection,window,outcome,*_=setup_review(dsn)
    before=read(dsn,user,instance,goal)
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,before))
    _,new=_outcome(dsn,user,instance,conv,goal,window.start_at,window=window,
                   previous=outcome.entity_id,disposition="NOT_MET")
    after=read(dsn,user,instance,goal)
    assert after.snapshot.outcome_observations[0].assessment_id==new.entity_id
    assert after.snapshot.outcome_observations[0].disposition=="NOT_MET"
    assert after.snapshot.strategy_reviews[0].state=="REQUIRES_REASSESSMENT"
    assert after.snapshot.recommendation=="REASSESS_EVIDENCE" and not after.snapshot.reviewable
    assert after.review_state=="REASSESSMENT_REQUIRED"


def test_bounded_sample_does_not_authorize_positive_learning_from_incomplete_history(dsn,postgres,monkeypatch):
    from test_strategy_effectiveness import _outcome,_review,_accept
    import persona_agent.goal_learning as owner
    user,instance,conv,goal,first,second,selection,window,*_=setup_review(
        dsn,feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE")
    next_window,outcome=_outcome(dsn,user,instance,conv,goal,window.end_at)
    _accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,next_window,outcome.entity_id))
    monkeypatch.setattr(owner,"MAX_REVIEWS",1)
    monkeypatch.setattr(owner,"MAX_OUTCOMES",1)
    view=read(dsn,user,instance,goal)
    assert view.snapshot.truncated and not view.snapshot.reviewable
    assert view.snapshot.recommendation=="REVIEW_MORE_EVIDENCE"
    with pytest.raises(VersionConflict,match="requires reassessment"):
        accept(dsn,user,instance,command(dsn,user,instance,conv,goal,view))


def test_concurrent_learning_reviews_require_exact_head_cas(dsn,postgres):
    from test_phase3_goals import call,actor,authorize
    user,instance,conv,goal,*_=setup_review(dsn)
    view=read(dsn,user,instance,goal)
    commands=[authorize(dsn,user,instance,command(dsn,user,instance,conv,goal,view,decision=decision))
              for decision in ("ACCEPT","REJECT")]
    def submit(cmd):
        try:
            return call(dsn,review_goal_learning,actor(user),cmd)
        except VersionConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as workers:
        results=list(workers.map(submit,commands))
    assert sum(result is not None for result in results)==1
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_learning_reviews WHERE goal_id=%s",(goal,)).fetchone()==(1,)


def test_late_feedback_withdrawal_rolls_back_learning_event_and_receipt(dsn,postgres,monkeypatch):
    from test_phase3_goals import call,actor,authorize
    from workflow_evidence_helpers import link_memory,invalidate
    import persona_agent.goal_learning as owner
    user,instance,conv,goal,first,second,selection,window,outcome,feedback,review=setup_review(dsn)
    saved=link_memory(dsn,user,instance,conv,feedback.evidence_turn_id)
    view=read(dsn,user,instance,goal)
    cmd=authorize(dsn,user,instance,command(dsn,user,instance,conv,goal,view))
    original=owner.lock_scope
    def expire_before_lock(cur,uid,iid):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return original(cur,uid,iid)
    with monkeypatch.context() as patch:
        patch.setattr(owner,"lock_scope",expire_before_lock)
        with pytest.raises(VersionConflict,match="learning evidence changed before commit"):
            call(dsn,review_goal_learning,actor(user),cmd)
    assert read(dsn,user,instance,goal).latest_learning_id is None
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_learning_reviews WHERE goal_id=%s",(goal,)).fetchone()==(0,)
        assert conn.execute(
            """SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s
               AND command_type='goal.learning.review.v1'""",(user,instance)).fetchone()==(0,)
        assert conn.execute(
            """SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s
               AND event_type='goal.learning.reviewed.v1'""",(user,instance)).fetchone()==(0,)


def procedure_setup(dsn,policy="PARAMETERIZED"):
    from test_phase3_goals import call,actor,turn
    from test_goal_dependency_readiness import create_root
    from test_strategy_effectiveness import _selection
    from test_phase3_runs import published
    from test_phase3_procedures import variant_command,definition
    from persona_agent.goal_contracts import ProposeGoalStrategyCommand
    from persona_agent.goal_state import propose_goal_strategy
    from persona_agent.procedure_state import create_personalized_approach
    from persona_agent.procedure_contracts import ProcedureDefinition
    # Use an adaptive method without parameters for the private-variant case.
    defined=definition(policy)
    if policy=="ADAPTIVE":
        defined=ProcedureDefinition.model_validate({**definition().model_dump(mode="python"),"policy":"ADAPTIVE"})
    user,persona,instance,conv,template=published(dsn,defined=defined)
    goal=create_root(dsn,user,instance,conv,"configure local TLS endpoint")
    candidates=[]
    for title in ("Dedicated local certificate","Alternative local certificate"):
        text="Consider "+title+" for the local endpoint."
        source=turn(dsn,user,instance,conv,text)
        cmd=ProposeGoalStrategyCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
            conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=text,
            goal_id=goal,strategy_id=uuid4(),title=title,approach="Review local TLS configuration",
            suitability_note="Isolated local test only")
        call(dsn,propose_goal_strategy,actor(user),cmd)
        candidates.append(cmd.strategy_id)
    first,second=candidates
    selection,start=_selection(dsn,user,instance,conv,goal,first)
    params={"hostname":"localhost","days":30} if policy=="PARAMETERIZED" else {}
    private=variant_command(dsn,user,instance,conv,template,1,params=params,goal=goal,strategy=first)
    call(dsn,create_personalized_approach,actor(user),private)
    return user,instance,conv,goal,first,second,selection,template,private.variant_id


def failed_run(dsn,setup,*,revision=1,cause="METHOD_MISMATCH",support=True):
    from test_phase3_goals import call,actor
    from test_phase3_runs import start_command,record
    from test_phase3_learning import evaluation_command
    from persona_agent.procedure_run_state import start_procedure_run
    from persona_agent.procedure_learning_state import evaluate_procedure_run
    user,instance,conv,goal,first,second,selection,template,variant=setup
    start=start_command(dsn,user,instance,conv,template,variant=variant,revision=revision)
    call(dsn,start_procedure_run,actor(user),start)
    step=record(dsn,user,instance,conv,start.run_id,1,"generate",1,"FAILED",
                detail="The method was not suitable for this local test environment.")
    cmd=evaluation_command(dsn,user,instance,conv,start.run_id,step.version,
        outcome="USER_REPORTED_FAILURE",cause=cause,
        step_events=(step.step_event_id,) if support else ())
    call(dsn,evaluate_procedure_run,actor(user),cmd)
    return start.run_id,cmd


@pytest.mark.parametrize("policy,expected",[("STABLE","DIAGNOSE_STABLE_METHOD"),
    ("PARAMETERIZED","CONSIDER_PARAMETER_CHANGE"),("ADAPTIVE","CONSIDER_PRIVATE_VARIANT")])
def test_learning_uses_actual_linked_method_runs_and_keeps_goal_outcome_unknown(dsn,postgres,policy,expected):
    from test_phase3_goals import call,actor
    from persona_agent.goal_state import list_goals
    setup=procedure_setup(dsn,policy)
    user,instance,conv,goal,first,second,selection,template,variant=setup
    assert read(dsn,user,instance,goal).snapshot.recommendation=="COLLECT_EVIDENCE"
    run1,eval1=failed_run(dsn,setup)
    initial=read(dsn,user,instance,goal)
    assert initial.snapshot.recommendation=="REVIEW_PROCEDURES"
    assert initial.snapshot.outcome_observations==() and initial.snapshot.strategy_reviews==()
    if policy!="STABLE":
        assert initial.snapshot.methods[0].next_review=="DIAGNOSE_METHOD_MISMATCH"
    run2,eval2=failed_run(dsn,setup)
    view=read(dsn,user,instance,goal)
    method,=view.snapshot.methods
    assert method.variant_id==variant and method.variant_revision==1
    assert method.reported_failure_count==2 and set(method.evaluation_ids)=={eval1.evaluation_id,eval2.evaluation_id}
    assert method.repeated_failure_causes==("METHOD_MISMATCH",) and method.next_review==expected
    before=call(dsn,list_goals,actor(user),instance)
    result=accept(dsn,user,instance,command(dsn,user,instance,conv,goal,view))
    after=read(dsn,user,instance,goal)
    assert after.review_state=="ACCEPTED" and after.accepted_recommendation=="REVIEW_PROCEDURES"
    assert after.latest_learning_id==result.entity_id
    assert call(dsn,list_goals,actor(user),instance)==before
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT current_revision FROM personalized_procedures WHERE variant_id=%s",
                            (variant,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM procedure_adaptation_proposals WHERE variant_id=%s",
                            (variant,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE goal_id=%s",(goal,)).fetchone()==(0,)


def test_approved_learning_can_inform_but_not_apply_existing_owner_adaptation(dsn,postgres):
    from test_phase3_goals import call,actor
    from test_phase3_learning import proposal_command,decide_command
    from persona_agent.procedure_learning_state import propose_procedure_adaptation,decide_procedure_adaptation
    from persona_agent.procedure_run_state import read_procedure_run
    setup=procedure_setup(dsn)
    user,instance,conv,goal,first,second,selection,template,variant=setup
    first_run,_=failed_run(dsn,setup)
    second_run,evaluation=failed_run(dsn,setup)
    view=read(dsn,user,instance,goal)
    assert view.snapshot.methods[0].next_review=="CONSIDER_PARAMETER_CHANGE"
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,view))
    before=call(dsn,read_procedure_run,actor(user),instance,second_run)
    proposal=proposal_command(dsn,user,instance,conv,evaluation.evaluation_id,variant,1,
                              params={"hostname":"localhost","days":45})
    call(dsn,propose_procedure_adaptation,actor(user),proposal)
    assert read(dsn,user,instance,goal).review_state=="ACCEPTED"
    decision=decide_command(dsn,user,instance,conv,proposal.proposal_id,1,"APPLY")
    applied=call(dsn,decide_procedure_adaptation,actor(user),decision)
    assert applied.action=="ADAPTATION_APPLIED" and applied.revision==2
    after=read(dsn,user,instance,goal)
    assert after.review_state=="REASSESSMENT_REQUIRED" and after.accepted_recommendation is None
    assert after.snapshot.methods==()
    assert {row.state for row in after.snapshot.procedure_observations}=={"HISTORICAL_REVISION"}
    assert after.snapshot.recommendation=="COLLECT_EVIDENCE"
    # The existing active run keeps its original pinned method and progress.
    persisted=call(dsn,read_procedure_run,actor(user),instance,second_run)
    assert persisted.variant_revision==before.variant_revision==1
    assert persisted.version==before.version and persisted.steps==before.steps
    failed_run(dsn,setup,revision=2)
    fresh=read(dsn,user,instance,goal)
    method,=fresh.snapshot.methods
    assert method.variant_revision==2 and method.reported_failure_count==1
    assert method.next_review=="DIAGNOSE_METHOD_MISMATCH"


def test_evaluation_supersession_and_reselection_do_not_reuse_old_experience(dsn,postgres):
    from test_phase3_goals import call,actor
    from test_phase3_learning import evaluation_command
    from test_strategy_effectiveness import _selection
    from persona_agent.procedure_learning_state import evaluate_procedure_run
    setup=procedure_setup(dsn)
    user,instance,conv,goal,first,second,selection,template,variant=setup
    run,old=failed_run(dsn,setup)
    view=read(dsn,user,instance,goal)
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,view))
    correction=evaluation_command(dsn,user,instance,conv,run,old.expected_run_version,
        outcome="UNKNOWN",prior=old.evaluation_id)
    call(dsn,evaluate_procedure_run,actor(user),correction)
    after=read(dsn,user,instance,goal)
    assert after.review_state=="REASSESSMENT_REQUIRED" and after.snapshot.recommendation=="COLLECT_EVIDENCE"
    method,=after.snapshot.methods
    assert method.evaluation_ids==(correction.evaluation_id,) and method.reported_failure_count==0
    _selection(dsn,user,instance,conv,goal,second)
    new_selection,_=_selection(dsn,user,instance,conv,goal,first)
    fresh=read(dsn,user,instance,goal)
    assert fresh.snapshot.selection_id==new_selection and new_selection!=selection
    assert fresh.snapshot.procedure_observations==() and fresh.snapshot.methods==()
    assert fresh.snapshot.recommendation=="COLLECT_EVIDENCE" and fresh.review_state=="REASSESSMENT_REQUIRED"


def test_withdrawn_procedure_evidence_hides_cause_and_invalidates_learning(dsn,postgres):
    from workflow_evidence_helpers import link_memory,invalidate
    setup=procedure_setup(dsn)
    user,instance,conv,goal,*_=setup
    run,assessment=failed_run(dsn,setup)
    view=read(dsn,user,instance,goal)
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,view))
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,assessment.evidence_turn_id),"EXPIRE")
    after=read(dsn,user,instance,goal)
    assert after.review_state=="REASSESSMENT_REQUIRED" and after.snapshot.stale_evidence
    assert after.snapshot.recommendation=="REASSESS_EVIDENCE"
    observed,=after.snapshot.procedure_observations
    assert observed.state=="STALE" and observed.evaluation_id==assessment.evaluation_id
    assert observed.outcome is None and observed.failure_cause is None and observed.source_turn_id is None
    assert after.snapshot.methods[0].next_review=="REASSESS_STALE_EVIDENCE"


def test_thirteenth_window_can_be_reviewed_without_reselection_or_favorable_fallback(dsn,postgres):
    from test_strategy_effectiveness import _outcome,_review,_accept
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,first,second,selection,old_window,_,feedback,old_review=setup_review(
        dsn,feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE")
    initial=read(dsn,user,instance,goal)
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,initial))
    saved=link_memory(dsn,user,instance,conv,feedback.evidence_turn_id)
    window=old_window
    for _ in range(12):
        window,outcome=_outcome(dsn,user,instance,conv,goal,window.end_at)
        _accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,window,outcome.entity_id))
    full=read(dsn,user,instance,goal)
    assert full.snapshot.truncated and not full.snapshot.reviewable
    scoped=read(dsn,user,instance,goal,review_window=window)
    assert scoped.snapshot.selection_id==selection and scoped.snapshot.reviewable
    assert scoped.snapshot.coverage.earlier_interval_unassessed
    assert not scoped.snapshot.coverage.selection_history_complete
    assert scoped.snapshot.coverage.outside_adverse_review_id==old_review.entity_id
    assert scoped.snapshot.coverage.outside_adverse_window==old_window
    assert scoped.snapshot.recommendation=="COLLECT_EVIDENCE"
    assert len(scoped.snapshot.strategy_reviews)==len(scoped.snapshot.outcome_observations)==1
    result=accept(dsn,user,instance,command(dsn,user,instance,conv,goal,scoped))
    assert read(dsn,user,instance,goal,review_window=window).review_state=="ACCEPTED"
    assert read(dsn,user,instance,goal).accepted_recommendation is None
    older=read(dsn,user,instance,goal,review_window=old_window)
    assert older.snapshot.recommendation=="REVIEW_ALTERNATIVES"
    assert older.snapshot.adverse_feedback_present
    # Out-of-window withdrawal invalidates even the conservative scoped
    # decision through the existing Memory revision; no favorable fallback.
    invalidate(dsn,user,instance,saved,"EXPIRE")
    after=read(dsn,user,instance,goal,review_window=window)
    assert after.latest_learning_id==result.entity_id
    assert after.review_state=="REASSESSMENT_REQUIRED"
    assert after.accepted_recommendation is None
    assert after.snapshot.recommendation=="COLLECT_EVIDENCE"
    old=read(dsn,user,instance,goal,review_window=old_window)
    assert old.snapshot.stale_evidence and not old.snapshot.reviewable
    assert old.snapshot.recommendation=="REASSESS_EVIDENCE"
    assert old.snapshot.strategy_reviews[0].feedback=="NOT_REPORTED"
    renewed=accept(dsn,user,instance,command(dsn,user,instance,conv,goal,after))
    assert renewed.entity_id!=result.entity_id
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_strategy_selections WHERE goal_id=%s",(goal,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM goal_strategy_effectiveness_reviews WHERE goal_id=%s",(goal,)).fetchone()==(13,)


def test_thirteenth_run_supports_scoped_diagnosis_without_partial_tuning(dsn,postgres):
    from test_phase3_goals import call,actor
    from test_phase3_learning import evaluation_command
    from persona_agent.procedure_learning_state import evaluate_procedure_run
    setup=procedure_setup(dsn)
    user,instance,conv,goal,first,second,selection,template,variant=setup
    first_run,old=failed_run(dsn,setup)
    initial=read(dsn,user,instance,goal)
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,initial))
    for _ in range(10):
        failed_run(dsn,setup)
    with postgres.connect(dsn,autocommit=True) as conn:
        start=conn.execute("SELECT clock_timestamp()").fetchone()[0]
    run12,_=failed_run(dsn,setup)
    run13,_=failed_run(dsn,setup)
    with postgres.connect(dsn,autocommit=True) as conn:
        end=conn.execute("SELECT clock_timestamp()").fetchone()[0]
    assert read(dsn,user,instance,goal).snapshot.truncated
    window=GoalOutcomeWindow(start_at=start,end_at=end)
    scoped=read(dsn,user,instance,goal,review_window=window)
    assert scoped.snapshot.reviewable and scoped.snapshot.selection_id==selection
    assert {o.run_id for o in scoped.snapshot.procedure_observations}=={run12,run13}
    assert scoped.snapshot.methods[0].next_review=="DIAGNOSE_METHOD_MISMATCH"
    assert scoped.snapshot.recommendation=="REVIEW_PROCEDURES"
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,scoped))
    assert read(dsn,user,instance,goal,review_window=window).review_state=="ACCEPTED"
    # Revisit the old interval and prove an exact evaluation correction
    # invalidates the relevant accepted advice without changing the method.
    with postgres.connect(dsn,autocommit=True) as conn:
        beginning=conn.execute("SELECT recorded_at FROM goal_strategy_selections WHERE selection_id=%s",(selection,)).fetchone()[0]
        first_end=conn.execute("SELECT created_at FROM procedure_runs WHERE run_id=%s",(first_run,)).fetchone()[0]
    old_window=GoalOutcomeWindow(start_at=beginning,end_at=first_end)
    old_view=read(dsn,user,instance,goal,review_window=old_window)
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,old_view))
    correction=evaluation_command(dsn,user,instance,conv,first_run,old.expected_run_version,
        outcome="UNKNOWN",prior=old.evaluation_id)
    call(dsn,evaluate_procedure_run,actor(user),correction)
    after=read(dsn,user,instance,goal,review_window=old_window)
    assert after.review_state=="REASSESSMENT_REQUIRED"
    assert after.snapshot.procedure_observations[0].evaluation_id==correction.evaluation_id
    assert after.snapshot.recommendation=="COLLECT_EVIDENCE"
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT current_revision FROM personalized_procedures WHERE variant_id=%s",(variant,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM procedure_runs WHERE variant_id=%s",(variant,)).fetchone()==(13,)


def test_scoped_review_window_bound_and_exact_approval(dsn,postgres,monkeypatch):
    from test_strategy_effectiveness import _outcome,_review,_accept
    from test_phase3_goals import call,actor,authorize
    import persona_agent.goal_learning as owner
    user,instance,conv,goal,first,second,selection,window,*_=setup_review(dsn)
    later,outcome=_outcome(dsn,user,instance,conv,goal,window.end_at)
    _accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,later,outcome.entity_id))
    combined=GoalOutcomeWindow(start_at=window.start_at,end_at=later.end_at)
    monkeypatch.setattr(owner,"MAX_REVIEWS",1)
    monkeypatch.setattr(owner,"MAX_OUTCOMES",1)
    oversized=read(dsn,user,instance,goal,review_window=combined)
    assert oversized.snapshot.truncated and not oversized.snapshot.reviewable
    with pytest.raises(VersionConflict,match="requires reassessment"):
        accept(dsn,user,instance,command(dsn,user,instance,conv,goal,oversized))
    scoped=read(dsn,user,instance,goal,review_window=later)
    assert scoped.snapshot.reviewable
    cmd=authorize(dsn,user,instance,command(dsn,user,instance,conv,goal,scoped))
    with pytest.raises(PermissionDenied):
        call(dsn,review_goal_learning,actor(user),cmd.model_copy(update={"review_window":window}))
    invalid=GoalOutcomeWindow(start_at=window.start_at-timedelta(seconds=1),end_at=window.end_at)
    with pytest.raises(VersionConflict,match="outside current selection"):
        read(dsn,user,instance,goal,review_window=invalid)
    accepted=call(dsn,review_goal_learning,actor(user),cmd)
    assert call(dsn,review_goal_learning,actor(user),cmd).replayed
    assert read(dsn,user,instance,goal,review_window=later).latest_learning_id==accepted.entity_id


def test_scoped_late_older_withdrawal_rolls_back_and_keeps_cas(dsn,postgres,monkeypatch):
    from test_strategy_effectiveness import _outcome,_review,_accept
    from test_phase3_goals import call,actor,authorize
    from workflow_evidence_helpers import link_memory,invalidate
    import persona_agent.goal_learning as owner
    user,instance,conv,goal,first,second,selection,old_window,_,feedback,_=setup_review(
        dsn,feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE")
    saved=link_memory(dsn,user,instance,conv,feedback.evidence_turn_id)
    later,outcome=_outcome(dsn,user,instance,conv,goal,old_window.end_at)
    _accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,later,outcome.entity_id))
    scoped=read(dsn,user,instance,goal,review_window=later)
    cmd=authorize(dsn,user,instance,command(dsn,user,instance,conv,goal,scoped))
    original=owner.lock_scope
    def expire_before_lock(cur,uid,iid):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return original(cur,uid,iid)
    with monkeypatch.context() as patch:
        patch.setattr(owner,"lock_scope",expire_before_lock)
        with pytest.raises(VersionConflict,match="learning evidence changed before commit"):
            call(dsn,review_goal_learning,actor(user),cmd)
    assert read(dsn,user,instance,goal,review_window=later).latest_learning_id is None
    view=read(dsn,user,instance,goal,review_window=later)
    commands=[authorize(dsn,user,instance,command(dsn,user,instance,conv,goal,view,decision=d))
              for d in ("ACCEPT","REJECT")]
    def submit(command):
        try:
            return call(dsn,review_goal_learning,actor(user),command)
        except VersionConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sum(r is not None for r in workers.map(submit,commands))==1
