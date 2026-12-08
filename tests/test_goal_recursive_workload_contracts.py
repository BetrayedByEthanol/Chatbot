"""F11.4b: explicit occurrence membership, no invented remaining capacity."""
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.goal_recursive_workload import task_demand, summarize, RecursiveWorkload
from persona_agent.planning_input_contracts import (
    AvailabilityInput, EffortRange, PlanningInputView, PlanningWindow,
    TaskEffortInput, UserTimeBudget,
)

NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
WINDOW = PlanningWindow(start_at=NOW, end_at=NOW+timedelta(days=7))


def task(**changes):
    values=dict(task_id=uuid4(),goal_id=uuid4(),version=1,executor="USER",
                effective_completion=False,status="PLANNED",needs_reassessment=False,
                recurring_window=None)
    values.update(changes)
    return SimpleNamespace(**values)


def effort(t, *, window=WINDOW, lo=30, hi=45, version=None, state="CURRENT"):
    value=TaskEffortInput(task_id=t.task_id,
        expected_task_version=t.version if version is None else version,
        estimate=EffortRange(min_minutes=lo,max_minutes=hi),window=window)
    return PlanningInputView(kind="TASK_EFFORT",subject_id=t.task_id,revision=1,
        event_id=uuid4(),state=state,value=value if state=="CURRENT" else None)


def availability(minutes):
    iid=uuid4()
    return PlanningInputView(kind="AVAILABILITY",subject_id=iid,revision=1,event_id=uuid4(),
        state="CURRENT",value=AvailabilityInput(budget=UserTimeBudget(
            window=WINDOW,available_minutes=minutes)))


def test_legacy_effort_shape_and_explicit_membership():
    t=task()
    old=effort(t,window=None).value
    assert "window" not in old.model_dump(mode="json")
    assert TaskEffortInput.model_validate(old.model_dump(mode="json"))==old
    assert effort(t).value.model_dump(mode="json")["window"]==WINDOW.model_dump(mode="json")
    with pytest.raises(ValidationError):
        TaskEffortInput(task_id=t.task_id,expected_task_version=1,estimate=None,window=WINDOW)


@pytest.mark.parametrize("kind,expected",[
    ("explicit","COUNTED"),("missing","WINDOW_UNKNOWN"),("partial","WINDOW_CONFLICT"),
    ("outside","OUTSIDE_WINDOW"),("slot","COUNTED"),("slot_conflict","WINDOW_CONFLICT"),
    ("stale_version","ESTIMATE_UNKNOWN"),("withdrawn","ESTIMATE_UNKNOWN"),
    ("stale_evidence","EVIDENCE_REVIEW"),("reported","EVIDENCE_REVIEW"),
    ("elapsed","EVIDENCE_REVIEW"),("agent",None),("complete",None),("cancelled",None),
])
def test_task_demand_uses_only_exact_approved_window(kind,expected):
    slot=PlanningWindow(start_at=NOW,end_at=NOW+timedelta(days=1))
    t=task()
    fact=effort(t)
    now=NOW
    if kind=="missing":
        fact=effort(t,window=None)
    elif kind=="partial":
        fact=effort(t,window=PlanningWindow(start_at=NOW-timedelta(days=1),end_at=NOW+timedelta(days=1)))
    elif kind=="outside":
        fact=effort(t,window=PlanningWindow(start_at=WINDOW.end_at,end_at=WINDOW.end_at+timedelta(days=1)))
    elif kind in ("slot","slot_conflict","withdrawn","elapsed"):
        t.recurring_window=slot
        fact=effort(t,window=WINDOW if kind=="slot_conflict" else None,
                    state="REASSESSMENT_REQUIRED" if kind=="withdrawn" else "CURRENT")
        if kind=="elapsed":
            now=slot.end_at
    elif kind=="stale_version":
        fact=effort(t,version=2)
    elif kind=="stale_evidence":
        t.needs_reassessment=True
    elif kind=="reported":
        t.status="USER_REPORTED_DONE"
    elif kind=="agent":
        t.executor="AGENT"
    elif kind=="complete":
        t.effective_completion=True
    elif kind=="cancelled":
        t.status="CANCELLED"
    result=task_demand(t,uuid4(),fact,WINDOW,now=now)
    if expected is None:
        assert result is None
    else:
        assert result.state==expected
        assert (result.min_minutes,result.max_minutes)==((30,45) if expected=="COUNTED" else (None,None))


@pytest.mark.parametrize("capacity,comparison",[
    (20,"SINGLE_MIN_EXCEEDS"),(50,"ADDITIVE_MIN_EXCEEDS"),
    (70,"ADDITIVE_MAX_EXCEEDS"),(90,"SATURATED"),(91,"KNOWN_TASK_SUM_FITS"),
])
def test_recursive_totals_are_a_scenario_not_actual_capacity(capacity,comparison):
    root,other=uuid4(),uuid4()
    a,b=task(),task()
    demands=(task_demand(a,root,effort(a),WINDOW),
             task_demand(b,other,effort(b),WINDOW))
    result=summarize(root=root,budget=availability(capacity),committed=True,
                     demands=demands,unresolved_roots=0,facts={})
    assert result.comparison==comparison
    assert (result.known_min_minutes,result.known_max_minutes)==(60,90)
    assert result.counted_tasks==2 and result.overlap=="NOT_ESTABLISHED"
    assert result.requires_review()==(capacity<=90)
    assert not result.dispatch_authorized


def test_unknown_demand_and_duplicate_identity_never_become_credit():
    t=task()
    root=uuid4()
    demand=task_demand(t,root,effort(t,window=None),WINDOW)
    budget=availability(120)
    result=summarize(root=root,budget=budget,committed=True,demands=(demand,),
                     unresolved_roots=1,facts={})
    assert result.comparison=="INCOMPLETE" and result.unresolved_tasks==1
    assert result.known_min_minutes==result.known_max_minutes==0
    assert result.evidence_sha256
    with pytest.raises(ValueError,match="duplicate"):
        summarize(root=root,budget=budget,committed=True,demands=(demand,demand),
                  unresolved_roots=0,facts={})


def test_limited_inventory_never_exposes_partial_totals():
    result=RecursiveWorkload(assessed_root_id=uuid4(),budget_event_id=uuid4(),
        window=WINDOW,available_minutes=120,assessed_root_committed=True,inventory_limited=True)
    assert result.comparison=="INVENTORY_LIMIT" and result.requires_review()
    assert result.known_min_minutes is None and result.known_max_minutes is None


def test_workload_and_semantic_contracts_import_without_psycopg():
    """Exercise a fresh import graph even when the parent suite has Psycopg."""
    code = """
import sys
sys.modules["psycopg"] = None
from persona_agent.goal_recursive_workload import RecursiveWorkload, TaskDemand
from persona_agent.goal_plan_semantics import SemanticPlanContext
assert "persona_agent.runtime" not in sys.modules
assert "recursive_workload" in SemanticPlanContext.model_json_schema()["properties"]
assert RecursiveWorkload.model_json_schema()
assert TaskDemand.model_json_schema()
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr
