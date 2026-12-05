"""Goal-owned dependency readiness and transaction-local admission fence.

The same current-evidence projection serves planning and new Task/closure
admission. It is not a dispatch grant or historical completion predicate.
"""
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_contracts import GoalDependencyReadinessView,GoalPrerequisiteView
from .goal_lifecycle import _lifecycle_projection
from .goal_outcome import _goal_source_current,_read_lineage,_lock_lineage_with_goals
from .goal_relationship_contracts import (
    MAX_ACTIVE_RELATIONSHIPS,reachable_dependency_edges,dependency_readiness_state,
)
from .goal_relationships import _active_edges,_graph_lock,_root,_project
from .goal_state import _goal,_read_selected
from .operation_contracts import require_idle
from .runtime import VersionConflict
from .task_state import _graph_read_lock
from .workflow_evidence import lock_scope


def _prerequisite(cur,actor,goal,origin_current):
    base=dict(goal_id=goal["goal_id"],goal_version=goal["version"],status=goal["status"])
    if not origin_current:
        return GoalPrerequisiteView(**base,state="REASSESSMENT_REQUIRED",reason="SOURCE_UNVERIFIED")
    if goal["status"]=="ABANDONED":
        return GoalPrerequisiteView(**base,state="REASSESSMENT_REQUIRED",reason="ABANDONED")
    if goal["status"]!="ACHIEVED":
        return GoalPrerequisiteView(**base,state="WAITING",reason="UNFINISHED")
    lifecycle=_lifecycle_projection(cur,actor,(goal,))
    return GoalPrerequisiteView(**base,closure_id=lifecycle.closure_id,
        assessment_id=lifecycle.assessment_id,epistemic_status=lifecycle.epistemic_status,
        state="SATISFIED" if lifecycle.effective_achievement else "REASSESSMENT_REQUIRED",
        reason="CURRENT_ACHIEVEMENT" if lifecycle.effective_achievement else "ACHIEVEMENT_UNVERIFIED")


def _dependency_edges(cur,uid,iid,root_id):
    rows=_active_edges(cur,uid,iid)
    if len(rows)>MAX_ACTIVE_RELATIONSHIPS:
        raise VersionConflict("Goal relationship graph exceeds bounded read")
    directed={(r["goal_id"],r["other_goal_id"]):r for r in rows
              if r["relationship_kind"]=="DEPENDS_ON"}
    try:
        reachable=reachable_dependency_edges(root_id,directed)
    except ValueError as exc:
        raise VersionConflict("Goal dependency graph requires reassessment") from exc
    selected=[directed[pair] for pair in reachable]
    prerequisite_ids=sorted({right for _,right in reachable})
    return selected,prerequisite_ids


def _project_readiness(cur,actor,root_id,selected,prerequisite_ids,goals):
    """Caller owns Task graph, relationship graph, Goal and Memory fences."""
    ids=(root_id,*prerequisite_ids)
    if not all(_root(goals[gid]) for gid in ids):
        raise VersionConflict("dependency readiness requires independent root Goals")
    origins={gid:_goal_source_current(cur,goals[gid]) for gid in ids}
    relationships=_project(cur,selected,goals)
    prerequisites=tuple(_prerequisite(cur,actor,goals[gid],origins[gid])
                        for gid in prerequisite_ids)
    state,reason=dependency_readiness_state(
        origin_current=origins[root_id],
        relationship_states=tuple(r.evidence_status for r in relationships),
        prerequisite_states=tuple(p.state for p in prerequisites))
    target=goals[root_id]
    return GoalDependencyReadinessView(goal_id=root_id,goal_version=target["version"],
        goal_status=target["status"],state=state,reason=reason,
        relationships=relationships,prerequisites=prerequisites)


def lock_dependency_admission(cur,actor,instance_id,goal_id):
    """Caller already holds shared/exclusive Task graph lock.

    Relationship edits are fenced before observing ancestry and dependencies.
    Acquire the entire union of ancestry and reachable prerequisite Goal
    rows in one sorted order; only the mutated Goal takes FOR UPDATE.
    The returned data is transaction-local, never a reusable certificate.
    """
    _graph_lock(cur,actor,instance_id,read=True)
    chain=_read_lineage(cur,actor,instance_id,goal_id)
    root_id=chain[-1]["goal_id"]
    selected,prerequisite_ids=_dependency_edges(cur,actor.user_id,instance_id,root_id)
    lineage,goals=_lock_lineage_with_goals(cur,actor,instance_id,chain,
                                         write=True,additional_ids=prerequisite_ids)
    return lineage,(root_id,selected,prerequisite_ids,goals)


class GoalDependencyBlocked(VersionConflict):
    """Current prerequisite constraint prevents new work, not a bad report."""


def lock_dependency_reads(cur,actor,instance_id,goal_ids,*,additional_goal_ids=()):
    """Shared fence for one or more run/read Goal bindings.

    Caller holds the Task graph fence, and any required Task/Run locks.
    Lock the union of both ancestries and reachable prerequisite roots in
    one UUID order, before any other Goal lock. No Memory lock here.
    """
    goal_ids=sorted(set(goal_ids))
    if not goal_ids:
        return {},()
    _graph_lock(cur,actor,instance_id,read=True)
    chains={gid:_read_lineage(cur,actor,instance_id,gid) for gid in goal_ids}
    roots=sorted({chain[-1]["goal_id"] for chain in chains.values()})
    edges={root:_dependency_edges(cur,actor.user_id,instance_id,root) for root in roots}
    ids={row["goal_id"] for chain in chains.values() for row in chain}
    ids.update(gid for _,prerequisites in edges.values() for gid in prerequisites)
    # Claim arbitration may need independently approved roots for a
    # preference proof. Lock these in the SAME sorted union, without
    # treating them as run bindings or adding prerequisite authority.
    ids.update(additional_goal_ids)
    goals={gid:_goal(cur,actor,instance_id,gid,lock="SHARE") for gid in sorted(ids)}
    lineages={}
    for gid,chain in chains.items():
        lineage=tuple(goals[row["goal_id"]] for row in chain)
        for i,(before,after) in enumerate(zip(chain,lineage)):
            if (before["parent_goal_id"]!=after["parent_goal_id"]
                or before["depth"]!=after["depth"] or after["depth"]!=len(lineage)-i-1):
                raise VersionConflict("Goal dependency ancestry changed")
        lineages[gid]=lineage
    return lineages,tuple((root,*edges[root],goals) for root in roots)


def dependency_alignment_snapshot(cur,actor,contexts):
    """Current dependency finding and exact JSON-safe ALIGN-01 pins.

    Caller owns Task/relationship/Goal locks and the late Memory fence.
    Empty pins mean no outgoing dependencies, not an execution grant.
    Keep prerequisite versions separate from ACTIVE ancestry version pins:
    prerequisite Goals must be effectively ACHIEVED, not ACTIVE.
    """
    blocker=None
    pins={}
    for root,selected,prerequisites,goals in contexts:
        if not selected:
            continue
        view=_project_readiness(cur,actor,root,selected,prerequisites,goals)
        pins[str(root)]={
            "state":view.state,"reason":view.reason,
            "relationships":{str(edge.relationship_id):edge.version
                             for edge in view.relationships},
            "prerequisites":{
                str(item.goal_id):{
                    "version":item.goal_version,
                    "closure_id":str(item.closure_id) if item.closure_id else None,
                    "assessment_id":str(item.assessment_id) if item.assessment_id else None,
                } for item in view.prerequisites},
        }
        if view.state!="SATISFIED" and (
            blocker is None or (blocker.state=="WAITING"
                                and view.state=="REASSESSMENT_REQUIRED")
        ):
            blocker=view
    return blocker,pins


def dependency_pins_match(saved,current):
    """Legacy NULL checks can only cover a currently edge-free root.

    Existing ancestry version checks still apply; do not backfill or invent
    proof that an older certificate examined any prerequisite.
    """
    return saved==current or (saved is None and not current)


def dependency_blocker(cur,actor,context):
    root_id,selected,prerequisite_ids,goals=context
    if not selected:
        return None
    readiness=_project_readiness(cur,actor,root_id,selected,prerequisite_ids,goals)
    if readiness.state=="SATISFIED":
        return None
    return readiness


def require_dependency_admission(cur,actor,context):
    """Check under the caller's late Memory fence; rollback on denial.

    A Goal with no outgoing root dependency retains its existing owner
    authorization contract. In particular this does not add a blanket
    origin gate to unrelated legacy Task creation. With edges, validate
    every reachable prerequisite and relationship, never just status.
    """
    blocked=dependency_blocker(cur,actor,context)
    if blocked is not None:
        raise GoalDependencyBlocked("Goal dependencies not satisfied: "+blocked.reason)


def read_goal_dependency_readiness(connection:Connection,actor:TrustedActor,
                                   instance_id:UUID,goal_id:UUID)->GoalDependencyReadinessView:
    """Evaluate every reachable prerequisite under one scoped read transaction.

    Lock order: selected persona, shared Task graph (achievement may use
    Task evidence), shared relationship graph, sorted Goal rows, late Memory
    scope. No owner writes or external inference under these locks.
    """
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        _graph_read_lock(cur,actor,instance_id)
        _graph_lock(cur,actor,instance_id,read=True)
        selected,prerequisite_ids=_dependency_edges(cur,actor.user_id,instance_id,goal_id)
        ids=sorted({goal_id,*prerequisite_ids})
        goals={gid:_goal(cur,actor,instance_id,gid,lock="SHARE") for gid in ids}
        lock_scope(cur,actor.user_id,instance_id)
        return _project_readiness(cur,actor,goal_id,selected,prerequisite_ids,goals)
