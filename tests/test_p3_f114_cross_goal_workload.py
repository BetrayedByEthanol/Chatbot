"""F11.4 real owner facts, bounded cross-root context, synthetic model findings."""
import json
from datetime import timedelta

import pytest

psycopg = pytest.importorskip("psycopg")

from persona_agent.conversation_contracts import ModelReply
from persona_agent.goal_plan_advice import assess_goal_plan
from persona_agent.goal_state import list_goals
from persona_agent.planning_input_contracts import (
    EffortRange, GoalPursuitInput, PlanningWindow, StrategyEffortInput, WindowedEffort,
)
from persona_agent.runtime import VersionConflict
from persona_agent.task_state import list_tasks
from test_goal_dependency_readiness import setup, version
from test_goal_planning import accept_contribution, contribution_command, create_planning_goal, plan
from test_p3_f84_contextual_goal_advice import ContextGateway, add_task, request
from test_p3_f112_planning_inputs import budget, record, window
from test_phase3_goals import actor, call
from test_strategy_effectiveness import _candidate, _selection
from workflow_evidence_helpers import invalidate, link_memory


class ExpansionGateway(ContextGateway):
    def generate(self, messages):
        reply=super().generate(messages)
        value=json.loads(reply.text)
        value["recommendation"]="ADDITIONAL_BRANCH_NEEDED"
        return ModelReply(model_id=reply.model_id,text=json.dumps(value))


def strategy_effort(dsn,user,instance,conv,goal,selection,w,lo,hi,revision=0):
    return record(dsn,user,instance,conv,StrategyEffortInput(
        goal_id=goal,expected_goal_version=version(dsn,user,instance,goal),
        selection_id=selection,estimate=WindowedEffort(window=w,
            effort=EffortRange(min_minutes=lo,max_minutes=hi))),revision)


def committed(dsn,user,instance,conv,goal,w,lo,hi):
    sid,_=_candidate(dsn,user,instance,conv,goal,"Selected approach")
    selection,_=_selection(dsn,user,instance,conv,goal,sid)
    record(dsn,user,instance,conv,GoalPursuitInput(goal_id=goal,
        expected_goal_version=version(dsn,user,instance,goal),commitment="COMMITTED"))
    result,cmd=strategy_effort(dsn,user,instance,conv,goal,selection,w,lo,hi)
    return selection,result,cmd


def test_cross_root_contention_stops_expansion_then_allows_complementary_review(dsn):
    user,instance,conv,(root,other)=setup(dsn,2)
    w=window()
    committed(dsn,user,instance,conv,root,w,80,90)
    committed(dsn,user,instance,conv,other,w,60,70)
    # Select the strategy before approving the child contribution.
    child=create_planning_goal(dsn,user,instance,conv,"inspect screws",parent=root)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,root,child))
    task=add_task(dsn,user,instance,conv,child,"Inspect four screws","Four screws inspected")
    other_task=add_task(dsn,user,instance,conv,other,"Inspect bracket","Bracket inspected")
    from persona_agent.planning_input_contracts import TaskEffortInput
    record(dsn,user,instance,conv,TaskEffortInput(task_id=task.task_id,
        expected_task_version=1,estimate=EffortRange(min_minutes=25,max_minutes=35)))
    record(dsn,user,instance,conv,budget(120,w))
    before_goals=call(dsn,list_goals,actor(user),instance)
    before_tasks=call(dsn,list_tasks,actor(user),instance,child)
    before_other=call(dsn,list_tasks,actor(user),instance,other)
    view=plan(dsn,user,instance,root)
    assert view.snapshot.reviewable and view.snapshot.additional_branch_candidate
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ExpansionGateway(conn)
        result=assess_goal_plan(conn,actor(user),request(instance,view),gateway)
        assert gateway.calls==1 and result.reason_code=="MODEL_ADVICE"
        assert result.finding.recommendation=="ADDITIONAL_BRANCH_NEEDED"
        assert result.recommendation=="NEEDS_CLARIFICATION"
        assert result.workload.comparison=="ADDITIVE_MIN_EXCEEDS"
        assert result.workload.known_min_minutes==140
        assert result.workload.known_max_minutes==160  # not 185 or 195
        assert result.workload.overlap=="NOT_ESTABLISHED"
        assert {r.goal_id for r in result.workload.roots}=={root,other}
        assert gateway.data["workload"]["expansion_requires_clarification"]
        assert not result.dispatch_authorized and result.approval_required
        record(dsn,user,instance,conv,budget(200,w),1)
        later=assess_goal_plan(conn,actor(user),request(instance,view),ExpansionGateway(conn))
        assert later.workload.comparison=="KNOWN_SUM_FITS"
        assert later.recommendation=="ADDITIONAL_BRANCH_NEEDED"
        assert not later.dispatch_authorized and later.approval_required
        assert plan(dsn,user,instance,root).latest_review_id is None
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",
                            (user,)).fetchone()==(0,)
    assert call(dsn,list_goals,actor(user),instance)==before_goals
    assert call(dsn,list_tasks,actor(user),instance,child)==before_tasks
    assert call(dsn,list_tasks,actor(user),instance,other)==before_other
    assert before_other[0].task_id==other_task.task_id


@pytest.mark.parametrize("change",["revision","withdrawal"])
def test_competing_root_changes_invalidate_advice_without_local_snapshot_change(dsn,change):
    user,instance,conv,(root,other)=setup(dsn,2)
    w=window()
    committed(dsn,user,instance,conv,root,w,30,40)
    selection,_,cmd=committed(dsn,user,instance,conv,other,w,30,40)
    add_task(dsn,user,instance,conv,root,"Inspect four screws","Four screws inspected")
    record(dsn,user,instance,conv,budget(120,w))
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id)
    view=plan(dsn,user,instance,root)
    def change_other():
        if change=="revision":
            strategy_effort(dsn,user,instance,conv,other,selection,w,90,100,1)
        else:
            invalidate(dsn,user,instance,saved,"EXPIRE")
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,callback=change_other)
        with pytest.raises(VersionConflict,match="semantic planning context changed"):
            assess_goal_plan(conn,actor(user),request(instance,view),gateway)
        assert gateway.calls==1
        assert plan(dsn,user,instance,root).snapshot_sha256==view.snapshot_sha256
        result=assess_goal_plan(conn,actor(user),request(instance,view),ContextGateway(conn))
        if change=="revision":
            assert result.workload.comparison=="ADDITIVE_MAX_EXCEEDS"
            assert result.workload.known_max_minutes==140
            assert result.recommendation=="NEEDS_CLARIFICATION"
        else:
            assert result.workload.comparison=="INCOMPLETE"
            assert result.workload.unresolved_count==1
            assert result.workload.known_max_minutes==40
            competing=next(r for r in result.workload.roots if r.goal_id==other)
            assert competing.reason=="ESTIMATE_UNKNOWN" and competing.estimate is None


def test_workload_inventory_limit_abstains_from_partial_total(dsn,monkeypatch):
    import persona_agent.goal_workload as owner
    user,instance,conv,(root,other)=setup(dsn,2)
    w=window()
    committed(dsn,user,instance,conv,root,w,30,40)
    child=create_planning_goal(dsn,user,instance,conv,"inspect screws",parent=root)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,root,child))
    add_task(dsn,user,instance,conv,child,"Inspect four screws","Four screws inspected")
    record(dsn,user,instance,conv,budget(120,w))
    monkeypatch.setattr(owner,"MAX_WORKLOAD_ROOTS",1)
    view=plan(dsn,user,instance,root)
    assert view.snapshot.reviewable and view.snapshot.additional_branch_candidate
    with psycopg.connect(dsn,autocommit=True) as conn:
        result=assess_goal_plan(conn,actor(user),request(instance,view),ExpansionGateway(conn))
        assert result.workload.comparison=="INVENTORY_LIMIT"
        assert result.workload.roots==() and result.workload.known_max_minutes is None
        assert result.recommendation=="NEEDS_CLARIFICATION"
        assert not result.dispatch_authorized
