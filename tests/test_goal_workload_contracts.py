"""F11.4 deterministic accounting and stopping contracts without a driver."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from persona_agent.goal_plan_semantics import (
    SemanticPlanContext, SemanticPlanFinding, owner_recommendation,
)
from persona_agent.goal_workload import RootEstimate, WorkloadComparison, root_estimate
from persona_agent.planning_input_contracts import (
    EffortRange, GoalPursuitInput, PlanningInputView, PlanningWindow,
    StrategyEffortInput, WindowedEffort,
)


def window():
    start = datetime(2026, 12, 8, 8, tzinfo=timezone.utc)
    return PlanningWindow(start_at=start, end_at=start + timedelta(days=7))


def entry(lo=None, hi=None, *, participation="COMMITTED"):
    fields = dict(goal_id=uuid4(), goal_version=1, title="Agreed objective",
                  participation=participation)
    if lo is None:
        return RootEstimate(**fields, reason=("NOT_COMMITTED" if participation=="NOT_COMMITTED"
            else "PURSUIT_UNKNOWN" if participation=="UNKNOWN" else "ESTIMATE_UNKNOWN"))
    return RootEstimate(**fields, reason="EXACT_WINDOW",
        pursuit_event_id=uuid4(), selection_id=uuid4(), estimate_event_id=uuid4(),
        estimate=EffortRange(min_minutes=lo, max_minutes=hi))


def comparison(roots, capacity, *, assessed=None, limited=False):
    return WorkloadComparison(assessed_root_id=assessed or roots[0].goal_id,
        budget_event_id=uuid4(), budget_state="CURRENT", window=window(),
        available_minutes=capacity, roots=tuple(roots), inventory_limited=limited)


@pytest.mark.parametrize("ranges,capacity,expected,stop", [
    ([(90,100),(50,60)],120,"ADDITIVE_MIN_EXCEEDS",True),
    ([(60,80),(30,50)],120,"ADDITIVE_MAX_EXCEEDS",True),
    ([(120,130),(10,15)],100,"SINGLE_MIN_EXCEEDS",True),
    ([(60,80),(20,30)],120,"KNOWN_SUM_FITS",False),
    ([(60,90),(20,30)],120,"KNOWN_SUM_FITS",True),
])
def test_additive_scenario_and_conservative_expansion(ranges, capacity, expected, stop):
    view = comparison([entry(*r) for r in ranges], capacity)
    assert view.comparison == expected
    assert view.known_min_minutes == sum(r[0] for r in ranges)
    assert view.known_max_minutes == sum(r[1] for r in ranges)
    assert view.expansion_requires_clarification is stop
    assert view.overlap == "NOT_ESTABLISHED" and not view.dispatch_authorized
    assert view.model_dump(mode="json")["comparison"] == expected


def test_unknown_is_not_free_and_inventory_limit_is_not_zero():
    known = entry(30,40)
    unknown = entry(participation="UNKNOWN")
    v = comparison([known,unknown], 120)
    assert v.comparison == "INCOMPLETE" and v.unresolved_count == 1
    assert v.known_max_minutes == 40 and v.expansion_requires_clarification
    limited = comparison([],120,assessed=known.goal_id,limited=True)
    assert limited.comparison == "INVENTORY_LIMIT"
    assert limited.known_min_minutes is None and limited.known_max_minutes is None
    assert limited.unresolved_count is None and limited.expansion_requires_clarification
    with pytest.raises(ValueError):
        comparison([known,known],120)


@pytest.mark.parametrize("case,expected", [
    ("same_instants","EXACT_WINDOW"),
    ("partial_overlap","WINDOW_MISMATCH"),
    ("unknown","ESTIMATE_UNKNOWN"),
    ("withdrawn","PURSUIT_UNKNOWN"),
    ("conditional","PURSUIT_CONDITIONAL"),
    ("expiry","PURSUIT_CONDITIONAL"),
    ("deferred","NOT_COMMITTED"),
    ("invalid_origin","GOAL_SOURCE_UNCURRENT"),
    ("paused","INACTIVE"),
])
def test_root_estimate_requires_current_exact_window_evidence(case, expected):
    goal,sid=uuid4(),uuid4()
    w=window()
    p=GoalPursuitInput(goal_id=goal,expected_goal_version=1,
        commitment="DEFERRED" if case=="deferred" else "COMMITTED",
        conditions="If I have time" if case=="conditional" else None,
        expires_at=w.end_at-timedelta(days=1) if case=="expiry" else None)
    pursuit=PlanningInputView(kind="PURSUIT",subject_id=goal,revision=1,event_id=uuid4(),
        state="REASSESSMENT_REQUIRED" if case=="withdrawn" else "CURRENT",
        value=None if case=="withdrawn" else p)
    tz=timezone(timedelta(hours=1))
    alternate=PlanningWindow(start_at=w.start_at.astimezone(tz),
        end_at=(w.end_at-timedelta(days=1) if case=="partial_overlap" else w.end_at).astimezone(tz))
    effort=PlanningInputView(kind="STRATEGY_EFFORT",subject_id=sid,revision=1,event_id=uuid4(),
        state="UNKNOWN" if case=="unknown" else "CURRENT",
        value=None if case=="unknown" else StrategyEffortInput(goal_id=goal,
            expected_goal_version=1,selection_id=sid,
            estimate=WindowedEffort(window=alternate,effort=EffortRange(min_minutes=30,max_minutes=40))))
    value=root_estimate(goal_id=goal,goal_version=1,title="Objective",active=case!="paused",
        source_valid=case!="invalid_origin",pursuit=pursuit,selection_id=sid,effort=effort,window=w)
    assert value.reason==expected
    assert (value.estimate is not None)==(case=="same_instants")


def test_workload_veto_is_advisory_and_does_not_forbid_independent_coverage():
    first,second,independent=entry(80,90),entry(60,70),entry(participation="NOT_COMMITTED")
    def decide(root, capacity, recommendation):
        workload=comparison([first,second,independent],capacity,assessed=root.goal_id)
        ctx=SemanticPlanContext(goal_id=root.goal_id,desired_outcome="Agreed objective",
            success_criterion="Agreed result",next_review="REVIEW_REMAINING_OBJECTIVE",
            additional_branch_candidate=True,coverage_supported=True,items=(),reports=(),
            workload=workload)
        finding=SemanticPlanFinding(recommendation=recommendation,goal_quote="Agreed objective",
            reason="There is distinct useful work to consider.",findings=(),
            changes_parent_objective=False,requires_new_permissions=False,
            creates_new_user_commitment=False)
        return owner_recommendation(ctx,finding)
    assert decide(first,120,"ADDITIONAL_BRANCH_NEEDED")=="NEEDS_CLARIFICATION"
    assert decide(first,120,"SUFFICIENT_FOR_NOW")=="NEEDS_CLARIFICATION"
    assert decide(independent,120,"SUFFICIENT_FOR_NOW")=="SUFFICIENT_FOR_NOW"
    assert decide(first,200,"ADDITIONAL_BRANCH_NEEDED")=="ADDITIONAL_BRANCH_NEEDED"
