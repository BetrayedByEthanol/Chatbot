"""F11.4b: actual owner approvals, scoped stopping and exact review renewal.

Synthetic model findings; PostgreSQL transactions use the real owners.
"""
import pytest

psycopg = pytest.importorskip("psycopg")
from psycopg.rows import dict_row

import test_phase3_goals as goals
from persona_agent.goal_decomposition import propose_derived_subgoal
from persona_agent.goal_plan_advice import assess_goal_plan
from persona_agent.goal_reviewed_gap import prepare_gap, check_gap
from persona_agent.goal_semantic_review import review_pending_subgoal
from persona_agent.goal_state import list_goals
from persona_agent.planning_input_contracts import EffortRange, GoalPursuitInput, TaskEffortInput
from persona_agent.runtime import VersionConflict
from persona_agent.task_state import list_tasks
from test_goal_dependency_readiness import setup, version
from test_goal_planning import (
    accept_contribution, accept_plan, contribution_command, create_planning_goal, plan, plan_command,
)
from test_p3_f84_contextual_goal_advice import add_task, request
from test_p3_f112_planning_inputs import budget, record, window
from test_p3_f114_cross_goal_workload import committed, ExpansionGateway
from test_phase3_goals import actor, call


def review_gate(dsn,user,instance,root,review):
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            prepared=prepare_gap(cur,actor(user),instance,root,review,write=False)
            return check_gap(cur,actor(user),instance,prepared,review)


def test_recursive_task_pressure_stops_reviewed_gap_and_requires_exact_renewal(dsn):
    user,instance,conv,(root,other)=setup(dsn,2)
    w=window()
    committed(dsn,user,instance,conv,root,w,20,25)
    committed(dsn,user,instance,conv,other,w,20,25)
    child=create_planning_goal(dsn,user,instance,conv,"inspect screws",parent=root)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,root,child))
    task=add_task(dsn,user,instance,conv,child,"Inspect four screws","Four screws inspected")
    competing=add_task(dsn,user,instance,conv,other,"Inspect bracket","Bracket inspected")
    for t,lo,hi in ((task,45,55),(competing,40,50)):
        record(dsn,user,instance,conv,TaskEffortInput(task_id=t.task_id,expected_task_version=1,
            estimate=EffortRange(min_minutes=lo,max_minutes=hi),window=w))
    record(dsn,user,instance,conv,budget(75,w))
    before_goals=call(dsn,list_goals,actor(user),instance)
    before_child=call(dsn,list_tasks,actor(user),instance,child)
    before_other=call(dsn,list_tasks,actor(user),instance,other)
    view=plan(dsn,user,instance,root)
    assert view.snapshot.additional_branch_candidate and view.expansion_context_sha256
    with psycopg.connect(dsn,autocommit=True) as conn:
        advice=assess_goal_plan(conn,actor(user),request(instance,view),ExpansionGateway(conn))
        assert advice.workload.comparison=="KNOWN_SUM_FITS"
        assert advice.workload.known_min_minutes==40
        assert advice.recursive_workload.comparison=="ADDITIVE_MIN_EXCEEDS"
        assert advice.recursive_workload.known_min_minutes==85
        assert advice.recursive_workload.known_max_minutes==105
        assert advice.recommendation=="NEEDS_CLARIFICATION"
        assert not advice.dispatch_authorized
    first=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"ADDITIONAL_BRANCH_NEEDED"))
    # Structural gap remains recorded; the owner refuses new derived work.
    with pytest.raises(VersionConflict,match="recursive workload clarification"):
        review_gate(dsn,user,instance,root,first.entity_id)
    record(dsn,user,instance,conv,budget(160,w),1)
    revised=plan(dsn,user,instance,root)
    assert revised.snapshot_sha256==view.snapshot_sha256
    assert revised.expansion_context_sha256!=view.expansion_context_sha256
    assert revised.review_state=="REASSESSMENT_REQUIRED"
    with pytest.raises(VersionConflict,match="workload context requires reassessment"):
        review_gate(dsn,user,instance,root,first.entity_id)
    fresh=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,revised,"ADDITIONAL_BRANCH_NEEDED"))
    assert review_gate(dsn,user,instance,root,fresh.entity_id)["reason"]
    assert call(dsn,list_goals,actor(user),instance)==before_goals
    assert call(dsn,list_tasks,actor(user),instance,child)==before_child
    assert call(dsn,list_tasks,actor(user),instance,other)==before_other
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)


def test_unreviewed_sibling_expansion_cannot_bypass_descendant_work(dsn):
    user,instance,conv,(root,other)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect screws",parent=root)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,root,child))
    add_task(dsn,user,instance,conv,child,"Inspect four screws","Four screws inspected")
    before=version(dsn,user,instance,root)
    draft=goals.generalized_command(dsn,instance,root,outcome="Inspect damaged part",
                                    criterion="Part inspected")
    with pytest.raises(VersionConflict,match="descendant coverage review"):
        call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),draft)
    assert version(dsn,user,instance,root)==before
    independent=goals.generalized_command(dsn,instance,other,outcome="Inspect fixture",
                                          criterion="Fixture inspected")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),independent).status=="PENDING_REVIEW"
    # Explicit user-approved complementary work remains an independent path.
    explicit=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=root)
    assert explicit!=draft.proposed_goal_id


def test_recorded_deferral_stops_only_affected_derived_expansion(dsn):
    user,instance,conv,(root,other)=setup(dsn,2)
    record(dsn,user,instance,conv,GoalPursuitInput(goal_id=root,
        expected_goal_version=version(dsn,user,instance,root),commitment="DEFERRED"))
    draft=goals.generalized_command(dsn,instance,root,outcome="Inspect part",criterion="Part inspected")
    with pytest.raises(VersionConflict,match="pursuit clarification"):
        call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),draft)
    independent=goals.generalized_command(dsn,instance,other,outcome="Inspect fixture",criterion="Fixture inspected")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),independent).status=="PENDING_REVIEW"


def test_permissive_context_revision_during_semantic_inference_supersedes_proposal(dsn):
    user,instance,conv,root=goals.approved_book_goal(dsn)
    w=window()
    record(dsn,user,instance,conv,GoalPursuitInput(goal_id=root,
        expected_goal_version=version(dsn,user,instance,root),commitment="COMMITTED"))
    record(dsn,user,instance,conv,budget(120,w))
    draft=goals.generalized_command(dsn,instance,root,outcome="Read 15 pages per day",
                                    criterion="Read 15 pages per day")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),draft).status=="PENDING_REVIEW"
    def revise():
        record(dsn,user,instance,conv,budget(150,w),1)
    gateway=goals.FakeSemanticGateway(goals.semantic_finding(),callback=revise)
    result=call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),
                goals.semantic_command(instance,draft.proposal_id),gateway)
    assert result.decision=="SUPERSEDED" and result.accepted_goal_event_id is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_records WHERE goal_id=%s",
                            (draft.proposed_goal_id,)).fetchone()==(0,)


@pytest.mark.parametrize("candidate,advance",[(True,False),(True,True),(False,True)])
def test_background_exact_context_rechecked_at_atomic_finalization(dsn,monkeypatch,candidate,advance):
    from datetime import datetime,timedelta,timezone
    import persona_agent.goal_planning_inputs as owner
    import test_p3_f112_planning_inputs as inputs
    from persona_agent.goal_autonomy import schedule_goal_evaluation,run_one_goal_evaluation
    from persona_agent.planning_input_contracts import PlanningWindow
    from test_mvp03a4_goal_autonomy import (
        closed_goal,ready,stage_actor,prioritize_goal_operation,OpportunityModel,outcome,
    )
    user,instance,root=closed_goal(dsn,monkeypatch)
    # The source-turn helper used by planning-input commands must also
    # deliver each turn; do not bypass the real Background readiness barrier.
    monkeypatch.setattr(inputs,"turn",goals.turn)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conv=conn.execute("SELECT source_conversation_id FROM goal_records WHERE goal_id=%s",
                          (root,)).fetchone()[0]
    now=datetime.now(timezone.utc)
    w=PlanningWindow(start_at=now+timedelta(minutes=5),end_at=now+timedelta(days=1))
    monkeypatch.setattr(owner,"_now",lambda cur: now)
    record(dsn,user,instance,conv,GoalPursuitInput(goal_id=root,
        expected_goal_version=version(dsn,user,instance,root),commitment="COMMITTED"))
    record(dsn,user,instance,conv,budget(120,w))
    ready(dsn,user,instance)
    job=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    assert job.goal_id==root
    prioritize_goal_operation(dsn,job.operation_id)
    def change():
        if advance:
            # FUTURE_WINDOW -> CURRENT is still permissible, but it is
            # different evidence from the exact pre-inference context.
            monkeypatch.setattr(owner,"_now",lambda cur: now+timedelta(minutes=10))
    gateway=OpportunityModel(outcome() if candidate else None,callback=change)
    if advance:
        with pytest.raises(VersionConflict,match="expansion context changed during inference"):
            call(dsn,run_one_goal_evaluation,gateway,worker_id="f114b-context-race")
    else:
        assert call(dsn,run_one_goal_evaluation,gateway,worker_id="f114b-exact-context")=="PROPOSED"
    assert gateway.calls==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",
                            (root,)).fetchone()==(0 if advance else 1,)
        assert conn.execute("SELECT count(*) FROM goal_subgoal_proposals WHERE parent_goal_id=%s",
                            (root,)).fetchone()==(0 if advance else 1,)
        status,proposal=conn.execute(
            "SELECT status,proposal_id FROM goal_autonomy_jobs WHERE operation_id=%s",
            (job.operation_id,)).fetchone()
        assert (status=="STAGED" and proposal is None) if advance else (status=="PROPOSED" and proposal is not None)
