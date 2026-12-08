"""F11.5 consolidated Goal planning acceptance: actual owner/scheduler paths.

Synthetic model findings, separately approved planning facts and real
PostgreSQL transactions; no physical work or independent semantic labels.
"""
from uuid import uuid4

import pytest

psycopg = pytest.importorskip("psycopg")

import test_phase3_goals as goals
import test_phase3_tasks as tasks
import test_p3_f112_planning_inputs as inputs
import test_strategy_effectiveness as strategies
from persona_agent.goal_autonomy import schedule_goal_evaluation, run_one_goal_evaluation
from persona_agent.goal_decomposition import propose_derived_subgoal
from persona_agent.goal_plan_advice import assess_goal_plan
from persona_agent.goal_semantic_review import review_pending_subgoal
from persona_agent.goal_state import list_goals
from persona_agent.lifecycle import (
    BackgroundReason, EnterBackgroundCommand, PrimaryActivityCommand,
    enter_background, record_primary_activity,
)
from persona_agent.planning_input_contracts import EffortRange, TaskEffortInput
from persona_agent.runtime import VersionConflict
from persona_agent.task_contracts import CreateTaskCommand
from persona_agent.task_state import create_task, list_tasks
from test_goal_dependency_readiness import version
from test_goal_planning import create_planning_goal, plan, plan_command, accept_plan
from test_mvp03a4_goal_autonomy import (
    GapModel, outcome, prioritize_goal_operation, ready, stage_actor,
)
from test_p3_f84_contextual_goal_advice import request
from test_p3_f114_cross_goal_workload import committed, ExpansionGateway
from test_phase4_preparation import (
    _close_fixture_turns, drive_to_critical, drive_critical, advance_to_readiness,
)

call = goals.call
actor = goals.actor


def add_user_work(dsn,user,instance,conv,goal,title,criterion):
    text = "Please add this agreed task: " + title
    source = goals.turn(dsn,user,instance,conv,text)
    cmd = CreateTaskCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=text,
        task_id=uuid4(),goal_id=goal,expected_goal_version=version(dsn,user,instance,goal),
        title=title,action_description=title,executor="USER",completion_criterion=criterion,
        evidence_requirement="Explicit user confirmation",
    )
    call(dsn,create_task,actor(user),tasks.approve(dsn,user,instance,cmd))
    return cmd.task_id


def return_foreground(dsn,user,instance):
    return call(dsn,record_primary_activity,actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex))


def next_ready(dsn,user,instance,presence_revision):
    entered = call(dsn,enter_background,actor(user),EnterBackgroundCommand(
        instance_id=instance,expected_generation=1,expected_presence_revision=presence_revision,
        reason=BackgroundReason.EXPLICIT_DEPARTURE,idempotency_key=uuid4().hex))
    epoch = entered.background_epoch
    drive_to_critical(dsn,user,instance,epoch=epoch,limit=96)
    assert drive_critical(dsn,user,instance,epoch=epoch,limit=48).stage=="ALIGNMENT_PENDING"
    assert advance_to_readiness(dsn,user,instance,epoch=epoch).stage=="READY"
    return epoch


@pytest.mark.parametrize("revise_after_proposal",[False,True])
def test_lazy_planning_stops_renews_and_preserves_independent_work(dsn,monkeypatch,revise_after_proposal):
    _close_fixture_turns(dsn,monkeypatch)
    # These two helper modules imported the turn function by name; use the
    # delivered-turn wrapper too so the actual readiness barrier is exercised.
    monkeypatch.setattr(inputs,"turn",goals.turn)
    monkeypatch.setattr(strategies,"turn",goals.turn)
    user,instance,conv,root = goals.approved_book_goal(dsn)
    other = create_planning_goal(dsn,user,instance,conv,"inspect mounting bracket")
    w = inputs.window()
    # Two distinct estimate scenarios. Root strategy totals fit even under
    # the tight budget; explicitly windowed Task totals do not.
    committed(dsn,user,instance,conv,root,w,20,25)
    committed(dsn,user,instance,conv,other,w,20,25)
    first = goals.generalized_command(dsn,instance,root,count=1)
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),first).status=="ACCEPTED"
    child = first.proposed_goal_id
    task = add_user_work(dsn,user,instance,conv,child,"Read 20 pages","20 pages read")
    independent = add_user_work(dsn,user,instance,conv,other,"Inspect four screws","Four screws inspected")
    for tid,lo,hi in ((task,45,55),(independent,40,50)):
        inputs.record(dsn,user,instance,conv,TaskEffortInput(
            task_id=tid,expected_task_version=1,window=w,
            estimate=EffortRange(min_minutes=lo,max_minutes=hi)))
    inputs.record(dsn,user,instance,conv,inputs.budget(75,w))
    before = {g.goal_id:g for g in call(dsn,list_goals,actor(user),instance)}
    before_work = {gid:call(dsn,list_tasks,actor(user),instance,gid) for gid in (child,other)}
    assert all(len(views)==1 and views[0].actionable for views in before_work.values())
    # No bypass through trusted local unreviewed sibling decomposition.
    draft = goals.generalized_command(dsn,instance,root,count=2)
    with pytest.raises(VersionConflict,match="descendant coverage review"):
        call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),draft)
    view = plan(dsn,user,instance,root)
    assert view.snapshot.additional_branch_candidate
    with psycopg.connect(dsn,autocommit=True) as conn:
        advice = assess_goal_plan(conn,actor(user),request(instance,view),ExpansionGateway(conn))
        assert advice.workload.comparison=="KNOWN_SUM_FITS"
        assert advice.recursive_workload.comparison=="ADDITIVE_MIN_EXCEEDS"
        assert advice.recursive_workload.known_min_minutes==85
        assert advice.recommendation=="NEEDS_CLARIFICATION"
        assert not advice.dispatch_authorized
    old = accept_plan(dsn,user,instance,plan_command(
        dsn,user,instance,conv,view,"ADDITIONAL_BRANCH_NEEDED"))
    # Structural review alone does not bypass the workload gate in actual P2
    # scheduling. The existing leaves have Tasks, so no unrelated fallback.
    ready(dsn,user,instance)
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_autonomy_jobs WHERE user_id=%s",
                            (user,)).fetchone()==(0,)
    returned = return_foreground(dsn,user,instance)
    inputs.record(dsn,user,instance,conv,inputs.budget(160,w),1)
    renewed_view = plan(dsn,user,instance,root)
    assert renewed_view.snapshot_sha256==view.snapshot_sha256
    assert renewed_view.expansion_context_sha256!=view.expansion_context_sha256
    assert renewed_view.review_state=="REASSESSMENT_REQUIRED"
    # Check that a current structural view and old workload digest cannot
    # be bound to a new approval receipt.
    stale = plan_command(dsn,user,instance,conv,renewed_view,"ADDITIONAL_BRANCH_NEEDED")
    stale = stale.model_copy(update={"expansion_context_sha256":view.expansion_context_sha256})
    with pytest.raises(VersionConflict,match="expansion context changed"):
        accept_plan(dsn,user,instance,stale)
    fresh = accept_plan(dsn,user,instance,plan_command(
        dsn,user,instance,conv,renewed_view,"ADDITIONAL_BRANCH_NEEDED"))
    assert fresh.entity_id!=old.entity_id
    epoch = next_ready(dsn,user,instance,returned.presence_revision)
    job = call(dsn,schedule_goal_evaluation,stage_actor(user),instance,epoch)
    assert job.goal_id==root
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,epoch).replayed
    prioritize_goal_operation(dsn,job.operation_id)
    gateway = GapModel(outcome(title="Daily reading",desired="Read 15 pages per day",
                              criterion="Read 15 pages per day"))
    assert call(dsn,run_one_goal_evaluation,gateway,worker_id="f115-reviewed-gap")=="PROPOSED"
    assert gateway.calls==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        pin,proposal,new_child,status = conn.execute(
            """SELECT j.plan_review_id,p.proposal_id,p.proposed_goal_id,p.status
               FROM goal_autonomy_jobs j JOIN goal_subgoal_proposals p ON p.proposal_id=j.proposal_id
               WHERE j.operation_id=%s""",(job.operation_id,)).fetchone()
        assert pin==fresh.entity_id and status=="PENDING_REVIEW"
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",
                            (root,)).fetchone()==(1,)
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,epoch) is None
    return_foreground(dsn,user,instance)
    if revise_after_proposal:
        # Even a permissive revision invalidates the exact pinned review,
        # not just a revision that changes the numeric comparison.
        inputs.record(dsn,user,instance,conv,inputs.budget(180,w),2)

        class NeverInfer:
            def generate(self,messages):
                raise AssertionError("stale workload pin must retire before inference")

        reviewer = NeverInfer()
    else:
        reviewer = goals.FakeSemanticGateway(goals.semantic_finding())
    cmd = goals.semantic_command(instance,proposal)
    result = call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),cmd,reviewer)
    assert result.decision==("SUPERSEDED" if revise_after_proposal else "ACCEPTED")
    after = {g.goal_id:g for g in call(dsn,list_goals,actor(user),instance)}
    assert set(after)==set(before) | (set() if revise_after_proposal else {new_child})
    assert after[root].desired_outcome==before[root].desired_outcome
    assert after[root].success_criterion==before[root].success_criterion
    assert after[root].status=="ACTIVE"
    assert after[other]==before[other]
    assert all(call(dsn,list_tasks,actor(user),instance,gid)==views
               for gid,views in before_work.items())
    # A proposal/adopted subgoal is not a Task, execution or achievement.
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE user_id=%s",
                            (user,)).fetchone()==(2,)
        assert conn.execute("SELECT count(*) FROM goal_autonomy_jobs WHERE user_id=%s",
                            (user,)).fetchone()==(1,)
    assert call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),cmd,reviewer).replayed
