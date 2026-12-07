"""F8.6 PostgreSQL regressions: existing owner commands, not fabricated grants."""
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

import test_phase3_goals as goals
import test_phase3_procedures as procedures
from test_goal_planning import plan,plan_command,accept_plan,create_planning_goal
from persona_agent.goal_planning import review_goal_plan
from test_goal_dependency_readiness import setup,version
from test_goal_relationships import change
from test_phase3_runs import published,start_command
from test_phase3_tasks import make_goal
from test_mvp06d_strategy_research import select_command
from test_mvp03a4_goal_autonomy import (
    closed_goal,ready,stage_actor,prioritize_goal_operation,OpportunityModel,outcome,
)
from test_phase4_preparation import _close_fixture_turns
from workflow_evidence_helpers import link_memory,invalidate

from persona_agent.conversation_contracts import ModelReply
from persona_agent.goal_autonomy import schedule_goal_evaluation,run_one_goal_evaluation
from persona_agent.goal_decomposition import propose_derived_subgoal
from persona_agent.goal_semantic_review import review_pending_subgoal
from persona_agent.goal_state import derive_weekly_walking_milestone,select_goal_strategy,list_goals
from persona_agent.lifecycle import record_primary_activity,PrimaryActivityCommand
from persona_agent.operation_contracts import StaleOperation
from persona_agent.procedure_state import create_personalized_approach
from persona_agent.procedure_run_state import start_procedure_run
from persona_agent.runtime import VersionConflict,StaleSelection,PermissionDenied


call=goals.call
actor=goals.actor


class NeverInfer:
    def generate(self,messages):
        raise AssertionError("a stale or blocked derived path must not invoke a model")


def foreground(dsn,user,instance):
    return call(dsn,record_primary_activity,actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex))


def linked_method(dsn):
    user,_,instance,conv,template=published(dsn)
    goal=make_goal(dsn,user,instance,conv)
    source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,source,goal,"Meal preparation")
    call(dsn,select_goal_strategy,actor(user),select_command(
        dsn,user,instance,conv,goal,strategy,version(dsn,user,instance,goal)))
    variant=procedures.variant_command(dsn,user,instance,conv,template,1,goal=goal,strategy=strategy)
    call(dsn,create_personalized_approach,actor(user),variant)
    return user,instance,conv,goal,template,variant.variant_id


def begin_run(dsn,user,instance,conv,template,variant):
    run=start_command(dsn,user,instance,conv,template,variant=variant,revision=1)
    call(dsn,start_procedure_run,actor(user),run)
    return run.run_id


def test_procedure_only_work_stops_legacy_proposal_and_scheduler_skips_to_independent_goal(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,conv,blocked,template,variant=linked_method(dsn)
    before=version(dsn,user,instance,blocked)
    run=begin_run(dsn,user,instance,conv,template,variant)
    view=plan(dsn,user,instance,blocked)
    assert view.snapshot.has_procedure_work is True
    assert view.snapshot.task_readiness is None
    assert view.snapshot.next_review=="EXISTING_WORK_REVIEW"
    assert version(dsn,user,instance,blocked)==before
    proposal=goals.generalized_command(dsn,instance,blocked,
        outcome="Prepare one vegetable lunch",criterion="One lunch prepared")
    with pytest.raises(VersionConflict,match="existing Procedure work"):
        call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),proposal)
    independent=create_planning_goal(dsn,user,instance,conv,"check independent fixture")
    ready(dsn,user,instance)
    job=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    assert job.goal_id==independent
    prioritize_goal_operation(dsn,job.operation_id)

    class Abstain:
        def generate(self,messages):
            assert json.loads(messages[1].content)["approved_goal"]["desired_outcome"]=="check independent fixture completed"
            return ModelReply(model_id="fixture",text='{"candidate":null}')

    assert call(dsn,run_one_goal_evaluation,Abstain(),worker_id="procedure-only-stop")=="NO_PROPOSAL"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_autonomy_jobs WHERE goal_id=%s",(blocked,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_subgoal_proposals WHERE parent_goal_id=%s",(blocked,)).fetchone()==(0,)
        assert conn.execute("SELECT status,task_id FROM procedure_runs WHERE run_id=%s",(run,)).fetchone()==("ACTIVE",None)
    foreground(dsn,user,instance)


@pytest.mark.parametrize("when",["before_review","during_review"])
def test_new_procedure_only_run_supersedes_existing_unpinned_semantic_candidate(dsn,when):
    user,instance,conv,goal,template,variant=linked_method(dsn)
    candidate=goals.generalized_command(dsn,instance,goal,outcome="Prepare one vegetable lunch",
                                       criterion="One lunch prepared")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),candidate).status=="PENDING_REVIEW"
    before=version(dsn,user,instance,goal)
    def start():
        begin_run(dsn,user,instance,conv,template,variant)
        assert version(dsn,user,instance,goal)==before
    if when=="before_review":
        start()
        gateway=NeverInfer()
    else:
        gateway=goals.FakeSemanticGateway(goals.semantic_finding(
            parent_quote="Balanced meals",child_quote="Prepare one vegetable lunch",
            contribution_reason="One vegetable lunch contributes to the approved balanced-meals goal."),
            callback=start)
    cmd=goals.semantic_command(instance,candidate.proposal_id)
    result=call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),cmd,gateway)
    assert result.decision=="SUPERSEDED" and result.accepted_goal_event_id is None
    assert call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),cmd,NeverInfer()).replayed
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_records WHERE goal_id=%s",
                            (candidate.proposed_goal_id,)).fetchone()==(0,)
        if when=="before_review":
            assert conn.execute("SELECT payload->>'reason' FROM events WHERE event_id=%s",
                                (result.event_id,)).fetchone()==("PLAN_ADMISSION_INVALIDATED",)
        else:
            assert gateway.calls==1


@pytest.mark.parametrize("decision,withdraw",[("SUFFICIENT_FOR_NOW",False),
    ("SUFFICIENT_FOR_NOW",True),("ADDITIONAL_BRANCH_NEEDED",False)])
def test_existing_coverage_cannot_be_bypassed_by_either_legacy_foreground_deriver(dsn,decision,withdraw):
    user,instance,goal=goals.approved_walking_root(dsn)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conv=conn.execute("SELECT source_conversation_id FROM goal_records WHERE goal_id=%s",(goal,)).fetchone()[0]
    view=plan(dsn,user,instance,goal)
    cmd=goals.authorize(dsn,user,instance,plan_command(dsn,user,instance,conv,view,decision))
    result=call(dsn,review_goal_plan,actor(user),cmd)
    if withdraw:
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.approval_turn_id),"EXPIRE")
        assert plan(dsn,user,instance,goal).review_state=="REASSESSMENT_REQUIRED"
    else:
        assert plan(dsn,user,instance,goal).review_state=="CURRENT"
    before=version(dsn,user,instance,goal)
    with pytest.raises(VersionConflict,match="requires current reviewed Goal gap"):
        call(dsn,derive_weekly_walking_milestone,goals.goal_decomposer(user),
             goals.derived_walking_cmd(instance,goal,count=1,version=before))
    with pytest.raises(VersionConflict,match="requires current reviewed Goal gap"):
        call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),
             goals.generalized_command(dsn,instance,goal,outcome="Complete 1 walk per week",
                                       criterion="Complete at least 1 walk per week"))
    assert version(dsn,user,instance,goal)==before
    assert plan(dsn,user,instance,goal).latest_review_id==result.entity_id
    # The user can explicitly revise their plan; not an autonomous grant.
    child=create_planning_goal(dsn,user,instance,conv,"inspect walking shoes",parent=goal)
    assert next(g for g in call(dsn,list_goals,actor(user),instance) if g.goal_id==child).parent_goal_id==goal
    assert plan(dsn,user,instance,goal).review_state=="REASSESSMENT_REQUIRED"


def test_unfinished_prerequisite_blocks_legacy_derivation_not_independent_goal(dsn):
    user,instance,conv,(blocked,prerequisite)=setup(dsn,2)
    change(dsn,user,instance,blocked,prerequisite)
    assert plan(dsn,user,instance,blocked).snapshot.next_review=="PREREQUISITE_BLOCKED"
    with pytest.raises(VersionConflict,match="Goal dependencies not satisfied"):
        call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),
             goals.generalized_command(dsn,instance,blocked,outcome="Inspect damaged part",
                                       criterion="Part inspected"))
    draft=goals.generalized_command(dsn,instance,prerequisite,outcome="Inspect the fixture",
                                    criterion="Fixture inspected")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),draft).status=="PENDING_REVIEW"


def test_report_withdrawn_after_legacy_stage_rejected_before_inference(dsn,monkeypatch):
    user,instance,root=closed_goal(dsn,monkeypatch)
    conv=uuid4()
    report,_=goals.outcome_report(dsn,user,instance,conv,root,version(dsn,user,instance,root),
                                "I finished reading a chapter.","PROGRESS")
    saved=link_memory(dsn,user,instance,conv,report.evidence_turn_id)
    ready(dsn,user,instance)
    job=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    assert job.goal_id==root
    prioritize_goal_operation(dsn,job.operation_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    with pytest.raises(VersionConflict,match="evidence invalidated"):
        call(dsn,run_one_goal_evaluation,NeverInfer(),worker_id="withdraw-before-legacy-inference")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status,proposal_id FROM goal_autonomy_jobs WHERE operation_id=%s",
                            (job.operation_id,)).fetchone()==("STAGED",None)
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",(root,)).fetchone()==(0,)
    foreground(dsn,user,instance)


def test_return_to_foreground_and_new_coverage_cannot_resurrect_staged_legacy_job(dsn,monkeypatch):
    user,instance,root=closed_goal(dsn,monkeypatch)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conv=conn.execute("SELECT source_conversation_id FROM goal_records WHERE goal_id=%s",(root,)).fetchone()[0]
    ready(dsn,user,instance)
    job=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,job.operation_id)
    before=version(dsn,user,instance,root)
    def new_review():
        foreground(dsn,user,instance)
        accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,
                    plan(dsn,user,instance,root),"SUFFICIENT_FOR_NOW"))
    model=OpportunityModel(outcome(),callback=new_review)
    with pytest.raises((StaleOperation,StaleSelection,PermissionDenied)):
        call(dsn,run_one_goal_evaluation,model,worker_id="return-then-review")
    assert model.calls==1 and version(dsn,user,instance,root)==before
    assert plan(dsn,user,instance,root).accepted_coverage_decision=="SUFFICIENT_FOR_NOW"
    with pytest.raises(VersionConflict,match="requires current reviewed Goal gap"):
        call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),
             goals.generalized_command(dsn,instance,root,count=1))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_subgoal_proposals WHERE parent_goal_id=%s",(root,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",(root,)).fetchone()==(0,)
        assert conn.execute("SELECT status FROM goal_autonomy_jobs WHERE operation_id=%s",(job.operation_id,)).fetchone()==("STAGED",)

def test_future_window_allows_foreground_definition_but_not_background_evaluation(dsn,monkeypatch):
    from datetime import timedelta
    from test_mvp06c_goal_cycles import _date_bounded_root, _current_utc_cycle
    from datetime import datetime,time,timezone
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,_=goals.seed(dsn)
    conv=uuid4()
    _,end=_current_utc_cycle(dsn,"day")
    root=_date_bounded_root(dsn,user,instance,conv,
        outcome="Read 3 books per month",criterion="Read at least 3 books per month",
        dates={"evaluation_start_at":datetime.combine(end+timedelta(days=1),time.min,tzinfo=timezone.utc)})
    child=goals.generalized_command(dsn,instance,root,count=1)
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),child).status=="ACCEPTED"
    # The leaf definition inherits the ancestor window at admission;
    # neither the root nor the future child is a Background opportunity.
    ready(dsn,user,instance)
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_autonomy_jobs WHERE user_id=%s",
                            (user,)).fetchone()==(0,)
    foreground(dsn,user,instance)


@pytest.mark.parametrize("candidate",[None,outcome()])
def test_background_window_rechecked_at_finalization_after_candidate_insert(dsn,monkeypatch,candidate):
    from datetime import timedelta
    from test_mvp06c_goal_cycles import _date_bounded_root
    import persona_agent.goal_autonomy as autonomy
    import persona_agent.goal_planning as planning
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,_=goals.seed(dsn)
    conv=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        now=conn.execute("SELECT clock_timestamp()").fetchone()[0]
    root=_date_bounded_root(dsn,user,instance,conv,
        outcome="Read 3 books per month",criterion="Read at least 3 books per month",
        dates={"evaluation_end_at":now+timedelta(days=1)})
    ready(dsn,user,instance)
    job=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    assert job.goal_id==root
    prioritize_goal_operation(dsn,job.operation_id)
    original=autonomy._finalize_goal_evaluation_locked
    within_window=planning._within_window

    def expired_at_finalization(cur,lease,**kwargs):
        # Advance only the time argument of the real window predicate at the
        # final owner fence, without changing approved dates, lease or rows.
        # The candidate path has already inserted its own child in this tx.
        if candidate is not None:
            assert cur.execute("SELECT count(*) AS n FROM goal_records WHERE parent_goal_id=%s",
                               (root,)).fetchone()["n"]==1
        with monkeypatch.context() as patch:
            patch.setattr(planning,"_within_window",
                lambda lineage,instant: within_window(lineage,instant+timedelta(days=2)))
            return original(cur,lease,**kwargs)

    monkeypatch.setattr(autonomy,"_finalize_goal_evaluation_locked",expired_at_finalization)
    gateway=OpportunityModel(candidate)
    with pytest.raises(VersionConflict,match="outside approved window"):
        call(dsn,run_one_goal_evaluation,gateway,worker_id="f86-window-finalization")
    assert gateway.calls==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status,proposal_id FROM goal_autonomy_jobs WHERE operation_id=%s",
                            (job.operation_id,)).fetchone()==("STAGED",None)
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",
                            (root,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_subgoal_proposals WHERE parent_goal_id=%s",
                            (root,)).fetchone()==(0,)
    foreground(dsn,user,instance)
