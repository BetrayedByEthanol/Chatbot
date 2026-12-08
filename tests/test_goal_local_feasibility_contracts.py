"""F11.3 deterministic contextual assessment contracts (no DB driver)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from persona_agent.goal_local_feasibility import assess_local, assess_pursuit, maturity
from persona_agent.goal_plan_semantics import (
    SemanticGoalContext, SemanticPlanContext, SemanticPlanFinding,
    SemanticPlanItem, SemanticTaskConstraints, owner_recommendation,
)
from persona_agent.planning_input_contracts import (
    AvailabilityInput, EffortRange, GoalPursuitInput, PlanningInputView,
    PlanningWindow, TaskEffortInput, UserTimeBudget,
)
from persona_agent.task_contracts import TaskRecurringWindow


NOW = datetime(2026, 12, 8, 8, tzinfo=timezone.utc)


def goal(*, parent=None, **changes):
    return SemanticGoalContext(goal_id=uuid4(),parent_goal_id=parent,goal_version=1,
        status="ACTIVE",creation_authority="USER_APPROVED",horizon="SHORT",
        strategy_state="NOT_SELECTED",**changes)


def pursuit(g, state, *, conditions=None):
    value=None
    fact_state=state
    if state in ("COMMITTED","DEFERRED","EXPLORING"):
        fact_state="CURRENT"
        value=GoalPursuitInput(goal_id=g.goal_id,expected_goal_version=1,
            commitment=state,conditions=conditions)
    return PlanningInputView(kind="PURSUIT",subject_id=g.goal_id,revision=1,
        event_id=uuid4(),state=fact_state,value=value)


def task(g, *, executor="USER", deadline=NOW+timedelta(minutes=90),
         recurrence=None, complete=False, waiting=False):
    return SemanticPlanItem(kind="TASK",entity_id=uuid4(),parent_goal_id=g.goal_id,
        description="Inspect the bracket",criterion="Inspection recorded",
        parent_outcome="Repair bracket",parent_criterion="Bracket repaired",
        executor=executor,status="USER_CONFIRMED" if complete else "PLANNED",
        actionable=not complete and not waiting,effective_completion=complete,
        blockers=("PREREQUISITE_NOT_CONFIRMED",) if waiting else (),
        unmet_dependencies=(uuid4(),) if waiting else (),
        task_constraints=SemanticTaskConstraints(deadline=deadline,recurring_window=recurrence))


def effort(t, lo, hi, *, state="CURRENT"):
    return PlanningInputView(kind="TASK_EFFORT",subject_id=t.entity_id,revision=1,
        event_id=uuid4(),state=state,
        value=TaskEffortInput(task_id=t.entity_id,expected_task_version=1,
            estimate=EffortRange(min_minutes=lo,max_minutes=hi)) if state=="CURRENT" else None)


def availability(minutes, *, end=NOW+timedelta(hours=2), start=NOW-timedelta(minutes=1)):
    return PlanningInputView(kind="AVAILABILITY",subject_id=uuid4(),revision=1,
        event_id=uuid4(),state="CURRENT",value=AvailabilityInput(
            budget=UserTimeBudget(window=PlanningWindow(start_at=start,end_at=end),
                                  available_minutes=minutes)))


def context(g, *, goals=None, items=(), facts=()):
    return SemanticPlanContext(goal_id=g.goal_id,desired_outcome="Repair bracket",
        success_criterion="Bracket repaired",next_review="EXISTING_WORK_REVIEW",
        additional_branch_candidate=True,coverage_supported=bool(items),
        items=items,reports=(),goal_contexts=goals or (g,),planning_inputs=facts)


@pytest.mark.parametrize("existing,branches,reviewable,structure,count", [
    (False,(),True,"OBJECTIVE_ONLY",0),
    (False,("UNREVIEWED",),False,"BRANCHES_DEFINED",0),
    (False,("CURRENT",),True,"BRANCHES_DEFINED",1),
    (True,("REASSESSMENT_REQUIRED",),False,"LOCAL_WORK_DEFINED",0),
])
def test_maturity_keeps_definition_and_currentness_separate(existing,branches,reviewable,structure,count):
    snapshot=SimpleNamespace(existing_work=existing,
        branches=tuple(SimpleNamespace(status="ACTIVE",alignment_reason="VALIDATED",
                       contribution_state=s) for s in branches),
        next_review="EXISTING_WORK_REVIEW" if reviewable else "CONTRIBUTION_REVIEW",
        reviewable=reviewable,additional_branch_candidate=reviewable and not existing)
    result=maturity(snapshot)
    assert result.structure==structure
    assert result.defined_branch_count==len(branches) and result.current_branch_count==count
    assert result.owner_reviewable is reviewable and not result.dispatch_authorized


@pytest.mark.parametrize("state,conditions,expected",[
    ("COMMITTED",None,"COMMITTED"),
    ("COMMITTED","If I have time","CONDITIONAL"),
    ("EXPLORING",None,"EXPLORING"),
    ("DEFERRED",None,"DEFERRED"),
    ("UNKNOWN",None,"UNKNOWN"),
    ("EXPIRED",None,"EXPIRED"),
    ("REASSESSMENT_REQUIRED",None,"REASSESSMENT_REQUIRED"),
])
def test_pursuit_state_does_not_infer_authority(state,conditions,expected):
    g=goal()
    fact=pursuit(g,state,conditions=conditions)
    projected=assess_pursuit(g.goal_id,fact)
    assert projected.state==expected and projected.event_id==fact.event_id
    assert assess_pursuit(g.goal_id,None).state=="UNRECORDED"
    with pytest.raises(ValueError,match="does not match"):
        assess_pursuit(uuid4(),fact)


@pytest.mark.parametrize("lo,hi,capacity,elapsed_fit,budget_fit,stop",[
    (30,40,120,"WITHIN_BOUND","WITHIN_BOUND",False),
    (91,100,120,"MIN_EXCEEDS_BOUND","WITHIN_BOUND",True),
    (30,100,120,"RANGE_EXCEEDS_BOUND","WITHIN_BOUND",True),
    (30,40,20,"WITHIN_BOUND","MIN_EXCEEDS_BOUND",True),
    (30,40,35,"WITHIN_BOUND","RANGE_EXCEEDS_BOUND",True),
    (30,40,0,"WITHIN_BOUND","MIN_EXCEEDS_BOUND",True),
    (90,90,90,"WITHIN_BOUND","WITHIN_BOUND",False),
])
def test_full_estimate_comparison_never_changes_readiness(lo,hi,capacity,elapsed_fit,budget_fit,stop):
    g=goal()
    t=task(g)
    f=effort(t,lo,hi)
    b=availability(capacity)
    a=assess_local(context(g,items=(t,),facts=(pursuit(g,"COMMITTED"),f,b)),now=NOW)
    entry,=a.tasks
    assert entry.readiness=="ACTIONABLE"
    assert entry.elapsed_fit==elapsed_fit and entry.budget_fit==budget_fit
    assert entry.budget_relation=="CONTAINED"
    assert entry.estimate_event_id==f.event_id and entry.availability_event_id==b.event_id
    assert entry.limiting_end_at==t.task_constraints.deadline
    assert a.blocks_positive_advice is stop
    assert a.disposition==("REVIEW_TIME_FIT" if stop else "REVIEW_DEFINED_WORK")
    assert not entry.dispatch_authorized and not a.dispatch_authorized


@pytest.mark.parametrize("case",["unbounded","partial","unknown_estimate","unknown_budget","agent","complete","waiting"])
def test_unknown_and_independent_effort_are_not_inferred_to_consume_budget(case):
    g=goal()
    t=task(g,deadline=None if case=="unbounded" else NOW+timedelta(minutes=90),
           executor="AGENT" if case=="agent" else "USER",
           complete=case=="complete",waiting=case=="waiting")
    f=effort(t,30,40,state="UNKNOWN" if case=="unknown_estimate" else
             "REASSESSMENT_REQUIRED" if case=="complete" else "CURRENT")
    b=availability(0 if case not in ("waiting",) else 120,
        end=NOW+timedelta(minutes=30) if case=="partial" else NOW+timedelta(hours=2))
    facts=(f,) if case=="unknown_budget" else (f,b)
    a=assess_local(context(g,items=(t,),facts=facts),now=NOW)
    entry,=a.tasks
    assert not a.blocks_positive_advice
    if case=="unbounded":
        assert entry.budget_relation=="NO_COMPARABLE_INTERVAL"
        assert entry.elapsed_fit==entry.budget_fit=="UNKNOWN"
    elif case=="partial":
        assert entry.budget_relation=="NOT_CONTAINED" and entry.budget_fit=="UNKNOWN"
    elif case=="unknown_estimate":
        assert entry.estimate_state=="UNKNOWN" and entry.budget_fit=="UNKNOWN"
    elif case=="unknown_budget":
        assert entry.availability_state=="UNRECORDED" and entry.budget_fit=="UNKNOWN"
    elif case=="agent":
        assert entry.budget_fit=="NOT_APPLICABLE" and entry.availability_event_id is None
    elif case=="complete":
        assert entry.readiness=="EFFECTIVELY_COMPLETE" and entry.elapsed_fit=="NOT_APPLICABLE"
    else:
        assert entry.readiness=="WAITING_PREREQUISITE" and entry.budget_fit=="WITHIN_BOUND"


def test_ancestor_and_recurring_bounds_are_compared_without_inventing_a_schedule():
    root=goal(evaluation_end_at=NOW+timedelta(minutes=80))
    child=goal(parent=root.goal_id,evaluation_start_at=NOW-timedelta(minutes=5))
    recurring=TaskRecurringWindow(start_at=NOW+timedelta(minutes=20),
        end_at=NOW+timedelta(minutes=100),calendar_timezone="UTC")
    t=task(child,deadline=NOW+timedelta(minutes=90),recurrence=recurring)
    a=assess_local(context(child,goals=(child,root),items=(t,),
        facts=(effort(t,60,61),availability(120))),now=NOW)
    entry,=a.tasks
    assert entry.window_state=="FUTURE"
    assert entry.explicit_start_at==recurring.start_at
    assert entry.limiting_end_at==root.evaluation_end_at
    assert entry.elapsed_fit=="RANGE_EXCEEDS_BOUND" and a.blocks_positive_advice
    valid=assess_local(context(child,goals=(child,root),items=(t,),
        facts=(effort(t,30,40),availability(120))),now=NOW)
    assert valid.tasks[0].window_state=="FUTURE" and not valid.blocks_positive_advice


def test_deferred_ancestor_is_not_inherited_positive_commitment():
    root=goal()
    child=goal(parent=root.goal_id)
    t=task(child)
    a=assess_local(context(child,goals=(child,root),items=(t,),
        facts=(pursuit(root,"DEFERRED"),)),now=NOW)
    states={p.goal_id:p.state for p in a.pursuits}
    assert states=={child.goal_id:"UNRECORDED",root.goal_id:"DEFERRED"}
    assert a.disposition=="DEFER_PURSUIT" and a.blocks_positive_advice
    assert a.tasks[0].pursuit_review_goals==(root.goal_id,)
    assert a.tasks[0].readiness=="ACTIONABLE"


def test_local_constraint_veto_overrides_positive_semantic_finding():
    g=goal()
    t=task(g)
    c=context(g,items=(t,),facts=(effort(t,30,40),availability(20)))
    a=assess_local(c,now=NOW)
    c=c.model_copy(update={"local_assessment":a})
    finding=SemanticPlanFinding(recommendation="SUFFICIENT_FOR_NOW",
        goal_quote="Repair bracket",reason="The defined inspection supports this objective.",
        findings=({"kind":"TASK","entity_id":t.entity_id,"verdict":"SUPPORTS",
            "evidence_quote":"Inspect the bracket","parent_quote":"Repair bracket",
            "measurable":True},),changes_parent_objective=False,
        requires_new_permissions=False,creates_new_user_commitment=False)
    assert owner_recommendation(c,finding)=="NEEDS_CLARIFICATION"
    assert owner_recommendation(c,finding.model_copy(update={
        "recommendation":"ADDITIONAL_BRANCH_NEEDED"}))=="NEEDS_CLARIFICATION"
    legacy=context(g,items=(t,))
    legacy=legacy.model_copy(update={"local_assessment":assess_local(legacy,now=NOW)})
    assert legacy.local_assessment.tasks[0].budget_fit=="UNKNOWN"
    assert owner_recommendation(legacy,finding)=="SUFFICIENT_FOR_NOW"


def test_empty_objective_is_not_mature_work_or_certified_feasible():
    g=goal()
    a=assess_local(context(g),now=NOW)
    assert a.tasks==() and a.disposition=="CLARIFY_OR_DECOMPOSE"
    assert a.pursuits[0].state=="UNRECORDED" and not a.dispatch_authorized


def test_contradictory_planning_bounds_require_review_without_an_estimate():
    g=goal(evaluation_start_at=NOW+timedelta(hours=2))
    t=task(g,deadline=NOW+timedelta(hours=1))
    a=assess_local(context(g,items=(t,)),now=NOW)
    entry,=a.tasks
    assert entry.window_state=="CONTRADICTORY"
    assert entry.elapsed_fit=="UNKNOWN"
    assert a.disposition=="REVIEW_TIME_FIT" and a.blocks_positive_advice
    assert entry.readiness=="ACTIONABLE"


def test_withdrawn_task_estimate_requires_evidence_review():
    g=goal()
    t=task(g)
    f=effort(t,30,40,state="REASSESSMENT_REQUIRED")
    a=assess_local(context(g,items=(t,),facts=(f,availability(120))),now=NOW)
    entry,=a.tasks
    assert entry.estimate_event_id==f.event_id
    assert entry.estimate_state=="REASSESSMENT_REQUIRED"
    assert entry.elapsed_fit==entry.budget_fit=="UNKNOWN"
    assert a.disposition=="REVIEW_RECORDED_EVIDENCE" and a.blocks_positive_advice


def test_withdrawn_availability_does_not_imply_zero_time():
    g=goal()
    t=task(g)
    b=PlanningInputView(kind="AVAILABILITY",subject_id=uuid4(),revision=2,
        event_id=uuid4(),state="REASSESSMENT_REQUIRED")
    a=assess_local(context(g,items=(t,),facts=(effort(t,30,40),b)),now=NOW)
    entry,=a.tasks
    assert entry.availability_event_id==b.event_id
    assert entry.availability_state=="REASSESSMENT_REQUIRED"
    assert entry.budget_fit=="UNKNOWN" and entry.budget_relation=="NO_CURRENT_BUDGET"
    assert not a.blocks_positive_advice  # structural advice only; no feasibility claim
