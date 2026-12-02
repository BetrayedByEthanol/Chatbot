"""Goal-owned, read-only dependency readiness for independent root Goals.

This first evaluation slice does not change Goal lifecycle, Task scheduling
or Operation gates. Existing local achievement evidence remains authoritative.
"""
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_contracts import GoalDependencyReadinessView,GoalPrerequisiteView
from .goal_lifecycle import _lifecycle_projection
from .goal_outcome import _goal_source_current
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
        rows=_active_edges(cur,actor.user_id,instance_id)
        if len(rows)>MAX_ACTIVE_RELATIONSHIPS:
            raise VersionConflict("Goal relationship graph exceeds bounded read")
        directed={(r["goal_id"],r["other_goal_id"]):r for r in rows
                  if r["relationship_kind"]=="DEPENDS_ON"}
        try:
            reachable=reachable_dependency_edges(goal_id,directed)
        except ValueError as exc:
            raise VersionConflict("Goal dependency graph requires reassessment") from exc
        selected=[directed[pair] for pair in reachable]
        prerequisite_ids=sorted({right for _,right in reachable})
        ids=sorted({goal_id,*prerequisite_ids})
        goals={gid:_goal(cur,actor,instance_id,gid,lock="SHARE") for gid in ids}
        if not all(_root(g) for g in goals.values()):
            raise VersionConflict("dependency readiness requires independent root Goals")
        lock_scope(cur,actor.user_id,instance_id)
        origins={gid:_goal_source_current(cur,g) for gid,g in goals.items()}
        relationships=_project(cur,selected,goals)
        prerequisites=tuple(_prerequisite(cur,actor,goals[gid],origins[gid])
                            for gid in prerequisite_ids)
        state,reason=dependency_readiness_state(
            origin_current=origins[goal_id],
            relationship_states=tuple(r.evidence_status for r in relationships),
            prerequisite_states=tuple(p.state for p in prerequisites))
        target=goals[goal_id]
        return GoalDependencyReadinessView(goal_id=goal_id,goal_version=target["version"],
            goal_status=target["status"],state=state,reason=reason,
            relationships=relationships,prerequisites=prerequisites)
