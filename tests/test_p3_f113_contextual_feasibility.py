"""F11.3 real owner evidence and model advice; no new execution authority."""
import json
from datetime import datetime, timedelta, timezone

import pytest

psycopg = pytest.importorskip("psycopg")

from persona_agent.conversation_contracts import ModelReply
from persona_agent.goal_plan_advice import assess_goal_plan
from persona_agent.goal_state import list_goals
from persona_agent.planning_input_contracts import EffortRange, GoalPursuitInput, TaskEffortInput
from persona_agent.runtime import VersionConflict
from persona_agent.task_state import list_tasks
from test_goal_dependency_readiness import setup, version
from test_goal_planning import accept_contribution, contribution_command, create_planning_goal, plan
from test_p3_f84_contextual_goal_advice import ContextGateway, NeverInfer, add_task, request
from test_p3_f112_planning_inputs import budget, record, window
from test_phase3_goals import actor, call
from test_phase3_tasks import priority


def set_pursuit(dsn,user,instance,conv,goal,state,revision=0,**changes):
    return record(dsn,user,instance,conv,GoalPursuitInput(
        goal_id=goal,expected_goal_version=version(dsn,user,instance,goal),
        commitment=state,**changes),revision)


def timed_task(dsn,user,instance,conv,goal,deadline,lo=30,hi=45):
    task=add_task(dsn,user,instance,conv,goal,"Inspect four screws","Four screws inspected")
    changed=priority(dsn,user,instance,conv,task.task_id,1,"SET_DEADLINE",deadline=deadline)
    record(dsn,user,instance,conv,TaskEffortInput(task_id=task.task_id,
        expected_task_version=changed.version,estimate=EffortRange(min_minutes=lo,max_minutes=hi)))
    return task


class UnmeasurableGateway(ContextGateway):
    def generate(self,messages):
        reply=super().generate(messages)
        value=json.loads(reply.text)
        value["findings"][0]["measurable"]=False
        return ModelReply(model_id=reply.model_id,text=json.dumps(value))


def test_actionable_task_exceeding_user_budget_requires_review_not_state_change(dsn):
    user,instance,conv,(root,other)=setup(dsn,2)
    w=window()
    set_pursuit(dsn,user,instance,conv,root,"COMMITTED")
    task=timed_task(dsn,user,instance,conv,root,w.start_at+timedelta(days=1))
    add_task(dsn,user,instance,conv,other,"Inspect bracket","Bracket inspected")
    record(dsn,user,instance,conv,budget(20,w))
    view=plan(dsn,user,instance,root)
    assert view.snapshot.reviewable
    before_goals=call(dsn,list_goals,actor(user),instance)
    before_tasks=call(dsn,list_tasks,actor(user),instance,root)
    assert before_tasks[0].actionable
    before_other=call(dsn,list_tasks,actor(user),instance,other)
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn)
        result=assess_goal_plan(conn,actor(user),request(instance,view),gateway)
        assessment=result.local_assessment
        entry,=assessment.tasks
        assert entry.task_id==task.task_id and entry.readiness=="ACTIONABLE"
        assert entry.elapsed_fit=="WITHIN_BOUND" and entry.budget_fit=="MIN_EXCEEDS_BOUND"
        assert entry.budget_relation=="CONTAINED"
        assert assessment.disposition=="REVIEW_TIME_FIT"
        assert result.maturity.structure=="LOCAL_WORK_DEFINED"
        assert result.maturity.owner_reviewable and gateway.calls==1
        assert result.model_reported_measurability=="ALL_ITEMS_MEASURABLE"
        assert result.finding.recommendation=="SUFFICIENT_FOR_NOW"
        assert result.recommendation=="NEEDS_CLARIFICATION"
        assert not result.practical_feasibility_established and not result.dispatch_authorized
        assert gateway.data["local_assessment"]["disposition"]=="REVIEW_TIME_FIT"
        assert plan(dsn,user,instance,root).latest_review_id is None

        # More approved availability resolves this numeric overage only.
        # It does not allocate time or establish actual feasibility.
        record(dsn,user,instance,conv,budget(60,w),1)
        later=assess_goal_plan(conn,actor(user),request(instance,view),ContextGateway(conn))
        assert later.local_assessment.tasks[0].budget_fit=="WITHIN_BOUND"
        assert later.local_assessment.disposition=="REVIEW_DEFINED_WORK"
        assert later.recommendation=="SUFFICIENT_FOR_NOW"
        assert not later.practical_feasibility_established
        caution=assess_goal_plan(conn,actor(user),request(instance,view),UnmeasurableGateway(conn))
        assert caution.maturity.structure=="LOCAL_WORK_DEFINED"
        assert caution.model_reported_measurability=="REVIEW_REQUIRED"
        assert caution.recommendation=="NEEDS_CLARIFICATION"
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",
                            (user,)).fetchone()==(0,)
    assert call(dsn,list_goals,actor(user),instance)==before_goals
    assert call(dsn,list_tasks,actor(user),instance,root)==before_tasks
    assert call(dsn,list_tasks,actor(user),instance,other)==before_other


def test_explicit_ancestor_deferral_skips_inference_but_independent_work_remains_reviewable(dsn):
    user,instance,conv,(root,other)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect screws",parent=root)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,root,child))
    add_task(dsn,user,instance,conv,child,"Inspect four screws","Four screws inspected")
    add_task(dsn,user,instance,conv,other,"Inspect bracket","Bracket inspected")
    set_pursuit(dsn,user,instance,conv,root,"DEFERRED")
    before=call(dsn,list_goals,actor(user),instance)
    child_tasks=call(dsn,list_tasks,actor(user),instance,child)
    child_view=plan(dsn,user,instance,child)
    with psycopg.connect(dsn,autocommit=True) as conn:
        result=assess_goal_plan(conn,actor(user),request(instance,child_view),NeverInfer())
        assert result.reason_code=="CONTEXTUAL_STOP" and result.finding is None
        assert result.model_reported_measurability=="UNASSESSED"
        assert result.local_assessment.disposition=="DEFER_PURSUIT"
        assert result.local_assessment.scope_pursuit_review==(root,)
        assert result.local_assessment.tasks[0].pursuit_review_goals==(root,)
        states={p.goal_id:p.state for p in result.local_assessment.pursuits}
        assert states=={root:"DEFERRED",child:"UNRECORDED"}
        assert not result.practical_feasibility_established and not result.dispatch_authorized
        independent=assess_goal_plan(conn,actor(user),request(instance,plan(dsn,user,instance,other)),ContextGateway(conn))
        assert independent.recommendation=="SUFFICIENT_FOR_NOW"
        assert independent.local_assessment.tasks[0].readiness=="ACTIONABLE"
    assert call(dsn,list_goals,actor(user),instance)==before
    assert call(dsn,list_tasks,actor(user),instance,child)==child_tasks


def test_unreviewed_branch_exposes_maturity_even_when_owner_stops(dsn):
    user,instance,conv,(root,)=setup(dsn,1)
    create_planning_goal(dsn,user,instance,conv,"inspect screws",parent=root)
    view=plan(dsn,user,instance,root)
    assert not view.snapshot.reviewable and view.snapshot.next_review=="CONTRIBUTION_REVIEW"
    with psycopg.connect(dsn,autocommit=True) as conn:
        result=assess_goal_plan(conn,actor(user),request(instance,view),NeverInfer())
        assert result.reason_code=="OWNER_STOP" and result.finding is None
        assert result.maturity.structure=="BRANCHES_DEFINED"
        assert result.maturity.defined_branch_count==1 and result.maturity.current_branch_count==0
        assert not result.maturity.owner_reviewable
        assert result.local_assessment is None
        assert result.model_reported_measurability=="UNASSESSED"


@pytest.mark.parametrize("change",["elapsed_threshold","pursuit_expiry"])
def test_contextual_time_transition_during_inference_discards_advice(dsn,monkeypatch,change):
    import persona_agent.goal_planning_inputs as owner
    user,instance,conv,(root,)=setup(dsn,1)
    now=datetime.now(timezone.utc)
    if change=="elapsed_threshold":
        timed_task(dsn,user,instance,conv,root,now+timedelta(minutes=90),lo=30,hi=60)
        later=now+timedelta(minutes=31)
    else:
        add_task(dsn,user,instance,conv,root,"Inspect four screws","Four screws inspected")
        set_pursuit(dsn,user,instance,conv,root,"COMMITTED",expires_at=now+timedelta(minutes=5))
        later=now+timedelta(minutes=6)
    monkeypatch.setattr(owner,"_now",lambda cur: now)
    view=plan(dsn,user,instance,root)
    assert view.snapshot.reviewable
    def advance():
        monkeypatch.setattr(owner,"_now",lambda cur: later)
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,callback=advance)
        with pytest.raises(VersionConflict,match="semantic planning context changed"):
            assess_goal_plan(conn,actor(user),request(instance,view),gateway)
        assert gateway.calls==1
        # The structural snapshot is unchanged; the new local facts,
        # not clock drift in a digest, invalidate the old recommendation.
        assert plan(dsn,user,instance,root).snapshot_sha256==view.snapshot_sha256
        result=assess_goal_plan(conn,actor(user),request(instance,view),ContextGateway(conn))
        assert result.recommendation=="NEEDS_CLARIFICATION"
        if change=="elapsed_threshold":
            assert result.local_assessment.tasks[0].elapsed_fit=="RANGE_EXCEEDS_BOUND"
            assert result.local_assessment.disposition=="REVIEW_TIME_FIT"
        else:
            assert result.local_assessment.pursuits[0].state=="EXPIRED"
            assert result.local_assessment.disposition=="CLARIFY_PURSUIT"
        assert plan(dsn,user,instance,root).latest_review_id is None
