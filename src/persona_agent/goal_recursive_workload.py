"""Bounded recursive USER Task demand; a scenario, not reserved capacity.

Only recorded windows and exact owner estimates contribute. Strategy
totals stay separate. This projection never authorizes or cancels work.
"""
import hashlib
import json
from datetime import timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from .goal_workload import workload_root_ids, root_estimate, project_root_workload
from .planning_input_contracts import PlanningWindow

# Keep contracts importable without Psycopg; owner exceptions are imported
# only inside the database-backed helpers below.

MAX_NODES = 64
MAX_TASKS = 128
_OVERAGE = frozenset(("SINGLE_MIN_EXCEEDS", "ADDITIVE_MIN_EXCEEDS",
                      "ADDITIVE_MAX_EXCEEDS", "SATURATED"))


def inventory_ids(cur, actor, instance_id, roots):
    """Bound the complete structural inventory before the sorted Goal locks."""
    from .runtime import VersionConflict
    if roots is None:
        return None
    if not roots:
        return ()
    cur.execute(
        """WITH RECURSIVE tree AS (
               SELECT goal_id FROM goal_records
               WHERE user_id=%s AND instance_id=%s AND goal_id=ANY(%s::uuid[])
               UNION ALL
               SELECT g.goal_id FROM goal_records g JOIN tree t ON g.parent_goal_id=t.goal_id
               WHERE g.user_id=%s AND g.instance_id=%s
           ) SELECT goal_id FROM tree LIMIT %s""",
        (actor.user_id, instance_id, list(roots), actor.user_id, instance_id, MAX_NODES+1))
    ids = tuple(r["goal_id"] for r in cur.fetchall())
    if len(ids) > MAX_NODES:
        return None
    if len(set(ids)) != len(ids):
        raise VersionConflict("recursive workload inventory is inconsistent")
    return tuple(sorted(ids))


class TaskDemand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: UUID
    task_version: int = Field(ge=1)
    goal_id: UUID
    root_id: UUID
    estimate_event_id: UUID | None = None
    window: PlanningWindow | None = None
    state: Literal["COUNTED", "OUTSIDE_WINDOW", "WINDOW_UNKNOWN",
                   "WINDOW_CONFLICT", "ESTIMATE_UNKNOWN", "EVIDENCE_REVIEW"]
    min_minutes: int | None = Field(default=None, ge=1)
    max_minutes: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def exact_count(self):
        if self.state == "COUNTED":
            if (self.estimate_event_id is None or self.window is None
                or self.min_minutes is None or self.max_minutes is None
                or self.min_minutes > self.max_minutes):
                raise ValueError("counted demand requires exact approved estimate and window")
        elif self.min_minutes is not None or self.max_minutes is not None:
            raise ValueError("unresolved demand cannot contribute minutes")
        return self


def _bounds(window):
    return (window.start_at.astimezone(timezone.utc),
            window.end_at.astimezone(timezone.utc))


def task_demand(task, root_id, fact, budget_window, *, now=None):
    """Project a single unfinished USER occurrence, without proration."""
    if task.executor != "USER" or task.effective_completion or task.status == "CANCELLED":
        return None
    if fact is not None and (fact.kind != "TASK_EFFORT" or fact.subject_id != task.task_id):
        raise ValueError("Task effort identity mismatch")
    base = dict(task_id=task.task_id, task_version=task.version, goal_id=task.goal_id,
                root_id=root_id, estimate_event_id=fact.event_id if fact else None)
    value = fact.value if fact is not None and fact.state == "CURRENT" else None
    recorded = value.window if value is not None else None
    slot = task.recurring_window
    if slot is not None:
        if recorded is not None and _bounds(recorded) != _bounds(slot):
            return TaskDemand(**base, state="WINDOW_CONFLICT")
        # A civil monthly slot is within the existing 90-day planning bound.
        window = PlanningWindow(start_at=slot.start_at, end_at=slot.end_at)
    else:
        window = recorded
    if window is None:
        return TaskDemand(**base, state="WINDOW_UNKNOWN")
    left, right = _bounds(window)
    start, end = _bounds(budget_window)
    if right <= start or left >= end:
        return TaskDemand(**base, window=window, state="OUTSIDE_WINDOW")
    if left < start or right > end:
        return TaskDemand(**base, window=window, state="WINDOW_CONFLICT")
    if (task.needs_reassessment or task.status == "USER_REPORTED_DONE"
        or (now is not None and right <= now.astimezone(timezone.utc))):
        return TaskDemand(**base, window=window, state="EVIDENCE_REVIEW")
    if value is None or value.expected_task_version != task.version:
        return TaskDemand(**base, window=window, state="ESTIMATE_UNKNOWN")
    return TaskDemand(**base, window=window, state="COUNTED",
                      min_minutes=value.estimate.min_minutes,
                      max_minutes=value.estimate.max_minutes)


class RecursiveWorkload(BaseModel):
    """Compact aggregate; digest pins exact Task and pursuit facts, not clock."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    assessed_root_id: UUID
    budget_event_id: UUID
    window: PlanningWindow
    available_minutes: int = Field(ge=0, le=129600)
    assessed_root_committed: bool
    inventory_limited: bool = False
    known_min_minutes: int | None = Field(default=None, ge=0)
    known_max_minutes: int | None = Field(default=None, ge=0)
    largest_min_minutes: int | None = Field(default=None, ge=0)
    counted_tasks: int = Field(default=0, ge=0, le=MAX_TASKS)
    unresolved_tasks: int = Field(default=0, ge=0, le=MAX_TASKS)
    unresolved_roots: int = Field(default=0, ge=0, le=16)
    evidence_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    overlap: Literal["NOT_ESTABLISHED"] = "NOT_ESTABLISHED"
    dispatch_authorized: Literal[False] = False

    @model_validator(mode="after")
    def shape(self):
        totals = (self.known_min_minutes, self.known_max_minutes, self.largest_min_minutes)
        if self.inventory_limited:
            if any(x is not None for x in totals) or self.evidence_sha256 is not None:
                raise ValueError("limited inventory cannot expose partial totals")
        elif (any(x is None for x in totals) or self.evidence_sha256 is None
              or not self.largest_min_minutes <= self.known_min_minutes <= self.known_max_minutes):
            raise ValueError("complete inventory requires consistent scenario totals")
        return self

    @computed_field
    @property
    def comparison(self) -> str:
        if self.inventory_limited:
            return "INVENTORY_LIMIT"
        if self.largest_min_minutes > self.available_minutes:
            return "SINGLE_MIN_EXCEEDS"
        if self.known_min_minutes > self.available_minutes:
            return "ADDITIVE_MIN_EXCEEDS"
        if self.known_max_minutes > self.available_minutes:
            return "ADDITIVE_MAX_EXCEEDS"
        if self.known_max_minutes == self.available_minutes:
            return "SATURATED"
        if self.unresolved_tasks or self.unresolved_roots:
            return "INCOMPLETE"
        return "KNOWN_TASK_SUM_FITS"

    def requires_review(self):
        return self.assessed_root_committed and (
            self.inventory_limited or self.comparison in _OVERAGE)


def summarize(*, root, budget, committed, demands, unresolved_roots, facts):
    """Use one Task identity once, never add Strategy or Procedure estimates."""
    if len({d.task_id for d in demands}) != len(demands):
        raise ValueError("duplicate Task demand")
    counted = [d for d in demands if d.state == "COUNTED"]
    digest = hashlib.sha256(json.dumps(
        {"tasks":[d.model_dump(mode="json") for d in sorted(demands,key=lambda d:d.task_id)],
         "facts":facts}, sort_keys=True, separators=(",",":")).encode()).hexdigest()
    return RecursiveWorkload(
        assessed_root_id=root, budget_event_id=budget.event_id,
        window=budget.value.budget.window, available_minutes=budget.value.budget.available_minutes,
        assessed_root_committed=committed,
        known_min_minutes=sum(d.min_minutes for d in counted),
        known_max_minutes=sum(d.max_minutes for d in counted),
        largest_min_minutes=max((d.min_minutes for d in counted),default=0),
        counted_tasks=len(counted),
        unresolved_tasks=sum(d.state not in ("COUNTED","OUTSIDE_WINDOW") for d in demands),
        unresolved_roots=unresolved_roots, evidence_sha256=digest)


def _lineage(gid, goals):
    from .runtime import VersionConflict
    ids = []
    while gid is not None:
        if gid in ids or len(ids) >= 6 or gid not in goals:
            raise VersionConflict("recursive workload ancestry changed")
        ids.append(gid)
        gid = goals[gid]["parent_goal_id"]
    return tuple(ids)


def project(cur, actor, instance_id, root, goals, budget, roots, ids, *, now):
    """Caller owns the graph and sorted Goal locks; final read also Memory.

    Unknown pursuit and unaligned branches never establish a known load.
    Current recurrence slots only; no speculative future occurrences.
    """
    from .goal_alignment import goal_alignment
    from .runtime import VersionConflict
    from .goal_outcome import _goal_source_current
    from .goal_planning_inputs import project_planning_input, project_planning_inputs
    from .task_state import _project_task_views
    from .procedure_semantic_context import GOAL_RUN_BINDINGS

    if budget is None or budget.value is None:
        return None
    window = budget.value.budget.window
    pursuit = project_planning_input(cur,actor,instance_id,"PURSUIT",root,now=now)
    committed = bool(pursuit.value is not None and pursuit.value.commitment == "COMMITTED"
                     and pursuit.value.conditions is None)
    base = dict(assessed_root_id=root,budget_event_id=budget.event_id,window=window,
                available_minutes=budget.value.budget.available_minutes,
                assessed_root_committed=committed)
    if roots is None or ids is None:
        return RecursiveWorkload(**base,inventory_limited=True)
    if not set(ids) <= goals.keys() or root not in roots:
        raise VersionConflict("recursive workload inventory changed; reread")
    pursuits = {p.subject_id:p for p in project_planning_inputs(
        cur,actor,instance_id,[("PURSUIT",gid) for gid in ids],now=now)}
    participation = {gid:root_estimate(goal_id=gid,goal_version=goals[gid]["version"],
        title=goals[gid]["title"],active=goals[gid]["status"]=="ACTIVE",
        source_valid=_goal_source_current(cur,goals[gid]),pursuit=pursuits.get(gid),
        selection_id=None,effort=None,window=window).participation for gid in roots}
    base["assessed_root_committed"] = participation[root] == "COMMITTED"
    facts = {"goals":[(str(gid),goals[gid]["version"],goals[gid]["status"]) for gid in ids],
             "pursuits":[p.model_dump(mode="json") for p in pursuits.values()],
             "participation":{str(gid):state for gid,state in participation.items()}}
    views = []
    uncertain = {gid for gid,state in participation.items() if state=="UNKNOWN"}
    for gid in ids:
        lineage = _lineage(gid,goals)
        rid = lineage[-1]
        if participation[rid] != "COMMITTED" or any(goals[g]["status"]!="ACTIVE" for g in lineage):
            continue
        if any(pursuits[g].state!="CURRENT" or pursuits[g].value.commitment!="COMMITTED"
               or pursuits[g].value.conditions is not None
               or (pursuits[g].value.expires_at is not None
                   and pursuits[g].value.expires_at < window.end_at)
               for g in lineage[:-1] if g in pursuits):
            uncertain.add(rid)
            continue
        if gid != rid and goal_alignment(cur,actor.user_id,instance_id,gid)[0]!="ELIGIBLE":
            uncertain.add(rid)
            continue
        # A standalone unfinished Procedure is not another Task estimate.
        # Its demand is unknown; a bound Task is already represented once.
        cur.execute(
            f"""SELECT EXISTS(SELECT 1 {GOAL_RUN_BINDINGS}
                WHERE p.goal_id=%s AND r.user_id=%s AND r.instance_id=%s
                  AND r.task_id IS NULL AND r.status IN ('ACTIVE','PAUSED','NEEDS_REVIEW')) AS present""",
            (gid,actor.user_id,instance_id))
        if cur.fetchone()["present"]:
            uncertain.add(rid)
        try:
            tasks = _project_task_views(cur,actor,instance_id,gid,active=True,
                dependency=None,now=now,limit=MAX_TASKS-len(views)+1,planning=True)
        except VersionConflict as exc:
            if "Task review budget exceeded" not in str(exc):
                raise
            return RecursiveWorkload(**base,inventory_limited=True)
        views.extend((rid,t) for t in tasks)
    # The existing batch helper permits at most 100 subjects.
    subjects = [("TASK_EFFORT",t.task_id) for _,t in views
                if t.executor=="USER" and not t.effective_completion]
    efforts = {}
    for offset in range(0,len(subjects),100):
        efforts.update((p.subject_id,p) for p in project_planning_inputs(
            cur,actor,instance_id,subjects[offset:offset+100],now=now))
    facts["efforts"] = [p.model_dump(mode="json") for p in efforts.values()]
    demands = tuple(d for rid,t in views
                    if (d:=task_demand(t,rid,efforts.get(t.task_id),window,now=now)) is not None)
    return summarize(root=root,budget=budget,committed=base["assessed_root_committed"],
                     demands=demands,unresolved_roots=len(uncertain),facts=facts)


def expansion_context(cur, actor, prepared, *, candidate_goal_id=None):
    """Stable owner evidence pin plus optional reason to stop derived expansion.

    An unrecorded input is not consent, but preserves the legacy bounded
    planning path. Only explicit recorded scope and resource facts constrain
    expansion here. A structural gap can be reviewed without granting work.
    """
    from .goal_planning_inputs import _now, project_planning_inputs, project_planning_input
    from .runtime import VersionConflict
    lineage, goals, _, (root, _, _, _) = prepared
    instance_id = lineage[0]["instance_id"]
    now = _now(cur)
    pursuits = project_planning_inputs(cur,actor,instance_id,
        [("PURSUIT",g["goal_id"]) for g in lineage],now=now)
    if not pursuits:
        return None, None
    facts = {"goal_id":str(lineage[0]["goal_id"]),
             "pursuits":[p.model_dump(mode="json") for p in pursuits]}

    def finish(reason=None):
        digest=hashlib.sha256(json.dumps(facts,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return digest, reason

    if any(g["status"]!="ACTIVE" for g in lineage):
        return finish("derived Goal expansion requires active lineage")
    if any(p.state!="CURRENT" or p.value.commitment!="COMMITTED"
           or p.value.conditions is not None for p in pursuits):
        return finish("derived Goal expansion requires pursuit clarification")
    root_committed = any(p.subject_id==root for p in pursuits)
    if not root_committed:
        return finish()
    budget = project_planning_input(cur,actor,instance_id,"AVAILABILITY",instance_id,now=now)
    facts["budget"]=budget.model_dump(mode="json")
    if budget.state=="UNRECORDED":
        return finish()
    if budget.value is None:
        return finish("derived Goal expansion requires current availability")
    roots = workload_root_ids(cur,actor,instance_id)
    ids = inventory_ids(cur,actor,instance_id,roots)
    # A deterministic legacy proposal may already have inserted its own
    # new child. Exclude that exact owner-created ID only on finalization.
    if ids is not None and candidate_goal_id is not None:
        ids = tuple(gid for gid in ids if gid != candidate_goal_id or gid in goals)
    if roots is not None and not set(roots) <= goals.keys():
        raise VersionConflict("cross-goal workload inventory changed; reread")
    result = project(cur,actor,instance_id,root,goals,budget,roots,ids,now=now)
    facts["recursive_workload"] = result.model_dump(mode="json")
    if not result.assessed_root_committed:
        return finish("derived Goal expansion requires full-window pursuit clarification")
    if result.requires_review():
        return finish("derived Goal expansion requires recursive workload clarification: "+result.comparison)
    # Reuse the existing independently calculated root Strategy scenario.
    # Never add it to the Task scenario or claim spare capacity.
    strategy = project_root_workload(cur,actor,instance_id,root,goals,(),(budget,),
                         {"root_ids":roots},now=now)
    facts["root_workload"] = strategy.model_dump(mode="json") if strategy is not None else None
    if (strategy is not None and (
        strategy.comparison in ("SINGLE_MIN_EXCEEDS","ADDITIVE_MIN_EXCEEDS","ADDITIVE_MAX_EXCEEDS")
        or (strategy.known_max_minutes is not None
            and strategy.known_max_minutes>=strategy.available_minutes)
        or (strategy.affects_existing_user_work() and strategy.expansion_requires_clarification))):
        return finish("derived Goal expansion requires root workload clarification: "+strategy.comparison)
    if result.comparison=="INCOMPLETE" and (
        strategy is None or strategy.comparison!="KNOWN_SUM_FITS"):
        return finish("derived Goal expansion requires workload evidence")
    return finish()


def require_expansion(cur, actor, prepared, *, candidate_goal_id=None):
    """Owner gate only for derived expansion, not explicit user work or dispatch."""
    from .runtime import VersionConflict
    digest, reason = expansion_context(cur,actor,prepared,candidate_goal_id=candidate_goal_id)
    if reason is not None:
        raise VersionConflict(reason)
    return digest
