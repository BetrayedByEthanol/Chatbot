"""Goal-owned bounded planning review; no autonomous expansion or outcome roll-up."""
import hashlib
import json
from uuid import uuid4

from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_alignment import goal_alignment
from .goal_contracts import ReviewGoalPlanCommand,GoalCommandResult
from .goal_contribution import contribution_review_state,_latest_evidence_id,_pins_current
from .goal_dependency_readiness import _dependency_edges,_project_readiness
from .goal_outcome import _read_lineage,_lock_lineage_with_goals
from .goal_planning_contracts import GoalPlanBranch,GoalPlanSnapshot,GoalPlanView,GoalTaskReadiness
from .goal_relationships import _graph_lock
from .goal_state import _MAX_CHILDREN,_MAX_SUBGOAL_DEPTH,_command,_publish,_read_selected,_version
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict
from .task_state import _graph_read_lock,_project_task_views
from .workflow_evidence import lock_scope,require_command_source,source_current,retained_review_current


# Explicit plan review is bounded independently of lifetime tree size.
_MAX_PLAN_NODES=32
_MAX_PLAN_TASKS=128
_MAX_PLAN_RUNS=24

_TASK_STOPS={
    "EVIDENCE_REVIEW":"TASK_EVIDENCE_REVIEW",
    "BLOCKED":"TASK_BLOCKED_REVIEW",
    "AWAITING_CONFIRMATION":"TASK_CONFIRMATION_REVIEW",
    "NO_CURRENT_TASKS":"TASK_WINDOW_REVIEW",
}


def _scope(goal):
    return goal["goal_id"],goal["user_id"],goal["instance_id"]


def _children(cur,actor,instance_id,goal_id):
    cur.execute(
        """SELECT goal_id FROM goal_records WHERE parent_goal_id=%s AND user_id=%s
           AND instance_id=%s ORDER BY goal_id LIMIT %s""",
        (goal_id,actor.user_id,instance_id,_MAX_CHILDREN+1))
    ids=tuple(row["goal_id"] for row in cur.fetchall())
    if len(ids)>_MAX_CHILDREN:
        raise VersionConflict("Goal planning child budget exceeded")
    return ids


def _subtree(cur,actor,instance_id,goal_id):
    """Bounded structural inventory; do not lock incrementally while traversing."""
    pending=[goal_id]
    seen={goal_id}
    children={}
    for gid in pending:
        branch_ids=_children(cur,actor,instance_id,gid)
        if any(child in seen for child in branch_ids):
            raise VersionConflict("Goal planning subtree requires reassessment")
        if len(seen)+len(branch_ids)>_MAX_PLAN_NODES:
            raise VersionConflict("Goal planning subtree exceeds review budget; review a smaller branch")
        children[gid]=branch_ids
        seen.update(branch_ids)
        pending.extend(branch_ids)
    return children


def _prepare(cur,actor,instance_id,goal_id,*,write,include_subtree=True,arbitration_rows=None,
             workload_inventory=None,authoritative_workload=False):
    # Shared Task/relationship graph, one sorted Goal union (ancestry,
    # bounded subtree, transitive prerequisites), then Memory. Never hold
    # a Goal row and acquire a second, unsorted branch or Operation lock.
    _graph_read_lock(cur,actor,instance_id)
    _graph_lock(cur,actor,instance_id,read=True)
    chain=_read_lineage(cur,actor,instance_id,goal_id)
    root=chain[-1]["goal_id"]
    edges,prerequisites=_dependency_edges(cur,actor.user_id,instance_id,root)
    subtree=_subtree(cur,actor,instance_id,goal_id) if include_subtree else {goal_id:()}
    # Optional advisory arbitration inventory: use the same graph fence
    # and sorted Goal union, before acquiring the Memory fence.
    arbitration_ids=set()
    if arbitration_rows is not None:
        from .goal_arbitration import _open_rows,_ordering_rows
        relevant=[row for row in _open_rows(cur,actor.user_id,instance_id)
                  if root in (row["goal_id"],row["other_goal_id"])]
        arbitration_rows.extend(_ordering_rows(cur,actor.user_id,instance_id,relevant))
        arbitration_ids={gid for row in arbitration_rows
                         for gid in (row["goal_id"],row["other_goal_id"])}
    # Workload advice needs the same sorted Goal union as arbitration.
    # Only pay for the bounded root inventory if availability was recorded.
    workload_ids=()
    if authoritative_workload and workload_inventory is None:
        workload_inventory={}
    if workload_inventory is not None:
        from .goal_planning_inputs import _head
        from .goal_workload import workload_root_ids
        from .goal_recursive_workload import inventory_ids
        if _head(cur,actor.user_id,instance_id,"AVAILABILITY",instance_id) is not None:
            workload_inventory["root_ids"]=workload_root_ids(cur,actor,instance_id)
            workload_inventory["recursive_ids"]=inventory_ids(
                cur,actor,instance_id,workload_inventory["root_ids"])
            workload_ids=tuple(set(workload_inventory["root_ids"] or ()) |
                               set(workload_inventory["recursive_ids"] or ()))
    lineage,goals=_lock_lineage_with_goals(cur,actor,instance_id,chain,write=write,
        additional_ids=(*subtree,*prerequisites,*arbitration_ids,*workload_ids))
    if workload_inventory is not None and "root_ids" in workload_inventory:
        if workload_root_ids(cur,actor,instance_id)!=workload_inventory["root_ids"]:
            raise VersionConflict("cross-goal workload inventory changed; reread")
        if inventory_ids(cur,actor,instance_id,workload_inventory["root_ids"])!=workload_inventory["recursive_ids"]:
            raise VersionConflict("recursive workload inventory changed; reread")
    if include_subtree and _subtree(cur,actor,instance_id,goal_id)!=subtree:
        raise VersionConflict("Goal planning branches changed; reread")
    if any(goals[child]["parent_goal_id"]!=parent
           or goals[child]["depth"]!=goals[parent]["depth"]+1
           for parent,children in subtree.items() for child in children):
        raise VersionConflict("Goal planning branch identity changed")
    return lineage,goals,subtree[goal_id],(root,edges,prerequisites,subtree)


def _work(cur,goal,*,ignore_proposal_id=None):
    # Structural existence and Task readiness are separate. Procedure-only
    # work remains a structural stop, not an asserted actionable Task.
    from .procedure_semantic_context import GOAL_RUN_BINDINGS
    scope=_scope(goal)
    cur.execute(
        f"""SELECT EXISTS(SELECT 1 FROM goal_records
                   WHERE parent_goal_id=%s AND user_id=%s AND instance_id=%s) AS children,
           EXISTS(SELECT 1 FROM goal_tasks WHERE goal_id=%s AND user_id=%s AND instance_id=%s
                   AND status<>'CANCELLED') AS existing_tasks,
           EXISTS(SELECT 1 {GOAL_RUN_BINDINGS}
                        WHERE (p.goal_id=%s OR t.goal_id=%s)
                          AND r.user_id=%s AND r.instance_id=%s
                          AND r.status<>'CANCELLED') AS existing_procedures,
           EXISTS(SELECT 1 FROM goal_subgoal_proposals WHERE parent_goal_id=%s
                   AND user_id=%s AND instance_id=%s AND status='PENDING_REVIEW'
                   AND (%s::uuid IS NULL OR proposal_id<>%s::uuid)) AS pending_review""",
        (*scope,*scope,goal["goal_id"],*scope,*scope,ignore_proposal_id,ignore_proposal_id))
    work=cur.fetchone()
    work["existing_work"]=work["existing_tasks"] or work["existing_procedures"]
    return work


def prepare_legacy_admission(cur,actor,instance_id,goal_id,*,write):
    """Use the bounded subtree and the same sorted Goal lock union.

    Empty branches do not alone prove planning sufficiency. Existing
    descendant work/reviews require explicit coverage assessment before
    unreviewed sibling expansion.
    """
    return _prepare(cur,actor,instance_id,goal_id,write=write,authoritative_workload=True)


def require_legacy_admission(cur,actor,prepared,*,background=False,
                             candidate_inserted=False,ignore_proposal_id=None,candidate_goal_id=None):
    """No-review derived admission, never an execution grant.

    Caller owns the selected persona, graph and sorted Goal locks. For a
    write, repeat under the late Memory fence; structural checks are already
    serialized by the parent UPDATE lock. A new review never becomes an
    implicit gap pin, even if its approval is later withdrawn.

    Background evaluation requires the current approved window, including
    after its own candidate insert. Trusted Foreground definition/planning
    may prepare future (or reassess past) milestones; inherited execution
    and recurring Task windows are enforced by their existing owners.
    """
    lineage,goals,_,(root,edges,prerequisites,subtree)=prepared
    goal=lineage[0]
    if any(g["status"]!="ACTIVE" for g in lineage):
        raise VersionConflict("goal or ancestor paused, abandoned or changed")
    if goal["depth"]>=_MAX_SUBGOAL_DEPTH:
        raise VersionConflict("goal decomposition depth limit")
    cur.execute(
        """SELECT 1 FROM goal_plan_reviews
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s LIMIT 1""",_scope(goal))
    if cur.fetchone() is not None:
        raise VersionConflict("goal decomposition requires current reviewed Goal gap")
    work=_work(cur,goal,ignore_proposal_id=ignore_proposal_id)
    if work["existing_tasks"]:
        raise VersionConflict("goal decomposition stopped at existing tasks")
    if work["existing_procedures"]:
        raise VersionConflict("goal decomposition stopped at existing Procedure work")
    # Traverse only ongoing nonretired branches. An empty branch is not
    # itself evidence of sufficient coverage, but existing work or review
    # must not be bypassed by the unreviewed legacy sibling path.
    pending=list(subtree[goal["goal_id"]])
    for gid in pending:
        branch=goals[gid]
        if branch["status"]!="ACTIVE":
            continue
        state,_=contribution_review_state(cur,branch,goals[branch["parent_goal_id"]])
        if state=="RETIRED":
            continue
        descendant=_work(cur,branch)
        if descendant["existing_work"] or descendant["pending_review"] or _latest(cur,branch) is not None:
            raise VersionConflict("goal decomposition requires descendant coverage review")
        pending.extend(subtree[gid])
    if background:
        # Only the finalizer of an already checked, newly inserted candidate
        # can skip the empty-leaf test. It cannot skip the time window.
        if not candidate_inserted and (work["children"] or work["pending_review"]):
            raise VersionConflict("legacy Goal evaluation requires an unreviewed empty leaf")
        from .goal_cycle_contracts import calendar_count_measure
        _,timezone=calendar_count_measure(goal["desired_outcome"],goal["success_criterion"])
        if timezone!="UTC":
            raise VersionConflict("local recurring planner owns occurrences")
        cur.execute("SELECT clock_timestamp() AS now")
        if not _within_window(lineage,cur.fetchone()["now"]):
            raise VersionConflict("goal decomposition outside approved window")
    decision,reason,_=goal_alignment(cur,actor.user_id,goal["instance_id"],goal["goal_id"])
    if decision!="ELIGIBLE":
        raise VersionConflict("Goal evaluation contribution requires reassessment: "+reason)
    dependency=_project_readiness(cur,actor,root,edges,prerequisites,goals)
    if dependency.state not in ("NO_PREREQUISITES","SATISFIED"):
        raise VersionConflict("Goal dependencies not satisfied: "+dependency.reason)
    report_id=_latest_evidence_id(cur,goal)
    if report_id is not None and not _pins_current(cur,goal,(report_id,)):
        raise VersionConflict("Goal evaluation evidence invalidated")
    from .goal_recursive_workload import require_expansion
    return require_expansion(cur,actor,prepared,candidate_goal_id=candidate_goal_id)


def _task_readiness(cur,actor,lineage,dependency,now,work,projections,context=None):
    """Use the Task owner's exact projection once per node and time sample."""
    goal=lineage[0]
    gid=goal["goal_id"]
    if context is not None:
        context["procedures"][gid]=work["existing_procedures"]
    if gid in projections:
        return projections[gid]
    if not work["existing_tasks"]:
        projections[gid]=None
        if context is not None:
            context["tasks"][gid]=()
        return None
    remaining=_MAX_PLAN_TASKS-sum(r.task_count for r in projections.values() if r is not None)
    views=_project_task_views(cur,actor,goal["instance_id"],gid,
        active=all(g["status"]=="ACTIVE" for g in lineage),
        dependency=dependency if dependency.state not in ("NO_PREREQUISITES","SATISFIED") else None,
        now=now,limit=remaining+1,planning=True)
    if context is not None:
        context["tasks"][gid]=views
    complete=tuple(t for t in views if t.effective_completion)
    stale=tuple(t for t in views if not t.effective_completion and t.needs_reassessment)
    ready=tuple(t for t in views if t.executor=="USER" and t.actionable and not t.needs_reassessment)
    awaiting=tuple(t for t in views if not t.needs_reassessment and
                   t.status=="USER_REPORTED_DONE" and t.blockers==("AWAITING_USER_CONFIRMATION",))
    blocked=len(views)-len(complete)-len(stale)-len(ready)-len(awaiting)
    state=("EVIDENCE_REVIEW" if stale else "ACTIONABLE_USER_WORK" if ready
           else "AWAITING_CONFIRMATION" if awaiting
           else "ALL_EFFECTIVELY_COMPLETE" if views and len(complete)==len(views)
           else "BLOCKED" if views else "NO_CURRENT_TASKS")
    encoded=json.dumps([v.model_dump(mode="json") for v in views],sort_keys=True,
                       separators=(",",":"),ensure_ascii=False)
    result=GoalTaskReadiness(state=state,task_count=len(views),actionable_user_count=len(ready),
        awaiting_confirmation_count=len(awaiting),effective_completion_count=len(complete),
        independently_verified_count=sum(t.independently_verified for t in complete),
        reassessment_count=len(stale),blocked_count=blocked,
        blocker_reasons=tuple(sorted({reason for t in views if not t.effective_completion
                                      for reason in t.blockers})),
        snapshot_sha256=_digest(encoded))
    projections[gid]=result
    return result


def _task_stop(readiness):
    return _TASK_STOPS.get(readiness.state) if readiness is not None else None


def _within_window(goals,now):
    return all((g["evaluation_start_at"] is None or g["evaluation_start_at"]<=now)
               and (g["evaluation_end_at"] is None or now<g["evaluation_end_at"])
               and (g["target_at"] is None or now<g["target_at"]) for g in goals)


def _procedure_pin(cur,actor,goal,work,method_pins):
    if not work["existing_procedures"]:
        return None
    gid=goal["goal_id"]
    if gid not in method_pins:
        from .procedure_semantic_context import procedure_work_pin
        remaining=_MAX_PLAN_RUNS-sum(count for _,count in method_pins.values())
        method_pins[gid]=procedure_work_pin(cur,actor,goal,remaining=remaining)
    return method_pins[gid][0]


def _branch(cur,actor,lineage,child,dependency,now,projections,method_pins,context=None):
    parent=lineage[0]
    decision,reason,_=goal_alignment(cur,actor.user_id,child["instance_id"],child["goal_id"])
    if child["creation_authority"]=="USER_APPROVED":
        state,rid=contribution_review_state(cur,child,parent)
    else:
        state,rid=contribution_review_state(cur,child,parent)
        if rid is None:
            state="DELEGATED_CURRENT" if decision=="ELIGIBLE" else "DELEGATED_UNVERIFIED"
        elif state=="CURRENT" and decision!="ELIGIBLE":
            state="REASSESSMENT_REQUIRED"
    work=_work(cur,child)
    task_readiness=_task_readiness(cur,actor,(child,*lineage),dependency,now,work,projections,context)
    procedure_pin=_procedure_pin(cur,actor,child,work,method_pins)
    report_id=_latest_evidence_id(cur,child)
    report_state=(None if report_id is None else
                  "CURRENT" if _pins_current(cur,child,(report_id,)) else "REASSESSMENT_REQUIRED")
    if child["status"]!="ACTIVE" or any(g["status"]!="ACTIVE" for g in lineage):
        next_review="INACTIVE"
    elif state=="RETIRED":
        next_review="RETIRED_CONTRIBUTION"
    elif decision!="ELIGIBLE":
        next_review="CONTRIBUTION_REVIEW"
    elif dependency.state not in ("NO_PREREQUISITES","SATISFIED"):
        next_review="PREREQUISITE_BLOCKED"
    elif not _within_window((child,*lineage),now):
        next_review="OUTSIDE_APPROVED_WINDOW"
    elif report_state=="REASSESSMENT_REQUIRED":
        next_review="EVIDENCE_REVIEW"
    elif work["pending_review"]:
        next_review="PENDING_REVIEW"
    elif _task_stop(task_readiness):
        next_review=_task_stop(task_readiness)
    elif work["existing_work"]:
        next_review="EXISTING_WORK_REVIEW"
    elif work["children"]:
        next_review="REVIEW_SUBPLAN"
    else:
        # Even at maximum decomposition depth an approved leaf may need
        # separate Task/Procedure planning, never automatic Task creation.
        next_review="REVIEW_LEAF"
    return GoalPlanBranch(goal_id=child["goal_id"],goal_version=child["version"],
        desired_outcome=child["desired_outcome"],success_criterion=child["success_criterion"],
        status=child["status"],contribution_state=state,contribution_review_id=rid,
        alignment_reason=reason,planning_state=next_review,
        existing_work=work["existing_work"],task_readiness=task_readiness,
        latest_report_id=report_id,report_state=report_state,
        has_procedure_work=True if work["existing_procedures"] else None,
        procedure_work_sha256=procedure_pin,
        pending_review=work["pending_review"],has_children=work["children"])


def _snapshot(cur,actor,lineage,goals,children,dependency_context,*,ignore_proposal_id=None,
              dependency=None,now=None,projections=None,method_pins=None,context=None):
    goal=lineage[0]
    root,edges,prerequisites,subtree=dependency_context
    if dependency is None:
        dependency=_project_readiness(cur,actor,root,edges,prerequisites,goals)
    alignment,reason,versions=goal_alignment(cur,actor.user_id,goal["instance_id"],goal["goal_id"])
    if now is None:
        cur.execute("SELECT clock_timestamp() AS now")
        now=cur.fetchone()["now"]
    if projections is None:
        projections={}
    if method_pins is None:
        method_pins={}
    work=_work(cur,goal,ignore_proposal_id=ignore_proposal_id)
    task_readiness=_task_readiness(cur,actor,lineage,dependency,now,work,projections,context)
    procedure_pin=_procedure_pin(cur,actor,goal,work,method_pins)
    branches=[]
    for gid in children:
        child=goals[gid]
        branch=_branch(cur,actor,lineage,child,dependency,now,projections,method_pins,context)
        # A nonleaf's structural existence does not establish sufficient
        # coverage. Recursively pin its current explicitly reviewed plan;
        # use the same locked Goal union, dependency and time projection.
        if (subtree[gid] and branch.status=="ACTIVE"
            and branch.alignment_reason=="VALIDATED"
            and branch.contribution_state in ("CURRENT","DELEGATED_CURRENT")):
            nested=_snapshot(cur,actor,(child,*lineage),goals,subtree[gid],
                             dependency_context,dependency=dependency,now=now,
                             projections=projections,method_pins=method_pins,context=context)
            encoded=_encode(nested)
            row=_latest(cur,child)
            current=_current(cur,child,row,nested,encoded)
            state=("CURRENT_SUFFICIENT" if current and row["decision"]=="SUFFICIENT_FOR_NOW"
                   else "CURRENT_GAP" if current else "REASSESSMENT_REQUIRED" if row else "UNREVIEWED")
            branch=branch.model_copy(update={"subplan_review_state":state,
                "subplan_review_id":row["review_id"] if row else None,
                "subplan_snapshot_sha256":_digest(encoded)})
        branches.append(branch)
    branches=tuple(branches)
    slots=_MAX_CHILDREN-len(children)
    report_id=_latest_evidence_id(cur,goal)
    report_state=("NO_REPORT" if report_id is None else
                  "CURRENT" if _pins_current(cur,goal,(report_id,)) else "REASSESSMENT_REQUIRED")
    unresolved=any(b.status=="ACTIVE" and b.contribution_state!="RETIRED"
                   and (b.contribution_state not in ("CURRENT","DELEGATED_CURRENT")
                        or b.alignment_reason!="VALIDATED") for b in branches)
    pending=work["pending_review"] or any(b.pending_review for b in branches)
    if any(g["status"]!="ACTIVE" for g in lineage):
        next_review="INACTIVE"
    elif alignment!="ELIGIBLE":
        next_review="ALIGNMENT_REVIEW"
    elif dependency.state not in ("NO_PREREQUISITES","SATISFIED"):
        next_review="PREREQUISITE_BLOCKED"
    elif not _within_window(lineage,now):
        next_review="OUTSIDE_APPROVED_WINDOW"
    elif report_state=="REASSESSMENT_REQUIRED":
        next_review="EVIDENCE_REVIEW"
    elif pending:
        next_review="PENDING_REVIEW"
    elif unresolved:
        next_review="CONTRIBUTION_REVIEW"
    elif any(b.planning_state=="EVIDENCE_REVIEW" for b in branches):
        next_review="EVIDENCE_REVIEW"
    elif _task_stop(task_readiness):
        next_review=_task_stop(task_readiness)
    elif any(b.planning_state in _TASK_STOPS.values() for b in branches):
        # A current contributing branch already has work needing repair,
        # confirmation or permission review. Do not expand around it.
        next_review=next(state for state in _TASK_STOPS.values()
                         if any(b.planning_state==state for b in branches))
    elif any(b.subplan_review_state not in (None,"CURRENT_SUFFICIENT") for b in branches):
        # Resolve existing deeper work before certifying or expanding this
        # parent. A recorded nested gap is not a license for another branch.
        next_review="REVIEW_SUBPLAN"
    elif work["existing_work"]:
        next_review="EXISTING_WORK_REVIEW"
    elif goal["depth"]>=_MAX_SUBGOAL_DEPTH:
        next_review="DEPTH_LIMIT"
    elif slots==0:
        next_review="BUDGET_EXHAUSTED"
    elif branches:
        next_review="REVIEW_REMAINING_OBJECTIVE"
    else:
        next_review="REVIEW_LEAF"
    reviewable=next_review in ("EXISTING_WORK_REVIEW","DEPTH_LIMIT","BUDGET_EXHAUSTED",
                              "REVIEW_REMAINING_OBJECTIVE","REVIEW_LEAF")
    snapshot=GoalPlanSnapshot(goal_id=goal["goal_id"],goal_version=goal["version"],
        desired_outcome=goal["desired_outcome"],success_criterion=goal["success_criterion"],
        lineage=versions,alignment_reason=reason,dependency=dependency,branches=branches,
        child_slots_remaining=slots,latest_parent_report_id=report_id,parent_report_state=report_state,
        existing_work=work["existing_work"],task_readiness=task_readiness,
        has_procedure_work=True if work["existing_procedures"] else None,
        procedure_work_sha256=procedure_pin,
        pending_review=pending,next_review=next_review,reviewable=reviewable,
        additional_branch_candidate=next_review in ("REVIEW_REMAINING_OBJECTIVE","REVIEW_LEAF"))
    if context is not None:
        context["plans"][goal["goal_id"]]=snapshot
    return snapshot


def _encode(snapshot):
    data=snapshot.model_dump(mode="json")
    # Optional evidence pins preserve older digests when absent. Existing
    # reviews that lacked now-relevant Task/report/Procedure facts require
    # reassessment, never silent reinterpretation.
    for key in ("task_readiness","has_procedure_work","procedure_work_sha256"):
        if data[key] is None:
            del data[key]
    for branch in data["branches"]:
        for key in ("subplan_review_state","subplan_review_id","subplan_snapshot_sha256","task_readiness",
                    "latest_report_id","report_state","has_procedure_work","procedure_work_sha256"):
            if branch[key] is None:
                del branch[key]
    return json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False)


def _digest(encoded):
    return hashlib.sha256(encoded.encode()).hexdigest()


def _latest(cur,goal):
    cur.execute(
        """SELECT r.*,e.event_type,e.trust_level,e.payload FROM goal_plan_reviews r
           JOIN events e ON e.event_id=r.event_id AND e.user_id=r.user_id AND e.instance_id=r.instance_id
           WHERE r.goal_id=%s AND r.user_id=%s AND r.instance_id=%s
           ORDER BY r.review_revision DESC LIMIT 1""",_scope(goal))
    return cur.fetchone()


def _review_context_pin(row):
    # The immutable, source-bound owner event carries the optional pin.
    # Older review events retain their exact historical payload.
    payload=row.get("payload")
    return payload.get("expansion_context_sha256") if isinstance(payload,dict) else None


def _payload(row):
    pin=row.get("expansion_context_sha256",_review_context_pin(row))
    data={**{k:str(row[k]) for k in ("review_id","goal_id","source_conversation_id",
                    "source_turn_id","approval_turn_id")},
        **{k:row[k] for k in ("goal_version","review_revision","decision","reason","snapshot_sha256")},
        "previous_review_id":str(row["previous_review_id"]) if row["previous_review_id"] else None,
        "parent_outcome_assessed":False,"goal_changed":False,"dispatch_authorized":False}
    if (row["decision"]=="ADDITIONAL_BRANCH_NEEDED" and isinstance(pin,str)
        and len(pin)==64 and all(ch in "0123456789abcdef" for ch in pin)):
        data["expansion_context_sha256"]=pin
    return data


def _current(cur,goal,row,snapshot,encoded):
    return bool(row and snapshot.reviewable and row["snapshot"]==encoded
        and retained_review_current(cur,goal["user_id"],goal["instance_id"],row["review_id"],"goal_plan")
        and row["snapshot_sha256"]==_digest(encoded)
        and row["event_type"]=="goal.plan.reviewed.v1" and row["trust_level"]=="AUTHENTICATED_USER"
        and row["payload"]==_payload(row)
        and source_current(cur,goal["user_id"],goal["instance_id"],
                           row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"]))


def read_goal_plan(connection,actor,instance_id,goal_id):
    """Read bounded recursive coverage pins, never expand the plan implicitly."""
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        prepared=_prepare(cur,actor,instance_id,goal_id,write=False,authoritative_workload=True)
        goal=prepared[0][0]
        lock_scope(cur,actor.user_id,instance_id)
        snapshot=_snapshot(cur,actor,*prepared)
        encoded=_encode(snapshot)
        row=_latest(cur,goal)
        current=_current(cur,goal,row,snapshot,encoded)
        from .goal_recursive_workload import expansion_context
        pin,_=expansion_context(cur,actor,prepared)
        if current and row["decision"]=="ADDITIONAL_BRANCH_NEEDED":
            current=_review_context_pin(row)==pin
        return GoalPlanView(snapshot=snapshot,snapshot_sha256=_digest(encoded),
            latest_review_id=row["review_id"] if row else None,
            review_state="CURRENT" if current else "REASSESSMENT_REQUIRED" if row else "UNREVIEWED",
            accepted_coverage_decision=row["decision"] if current else None,
            accepted_reason=row["reason"] if current else None,expansion_context_sha256=pin)


def review_goal_plan(connection,actor,command:ReviewGoalPlanCommand):
    """Record the user's current coverage judgment, not a proposal/Task grant."""
    if type(command) is not ReviewGoalPlanCommand:
        raise TypeError("expected validated Goal plan review")
    def apply(cur,who,cmd,receipt):
        prepared=_prepare(cur,who,cmd.instance_id,cmd.goal_id,write=True,authoritative_workload=True)
        goal=prepared[0][0]
        _version(goal,cmd.expected_goal_version)
        prior=_latest(cur,goal)
        if (prior["review_id"] if prior else None)!=cmd.expected_previous_review_id:
            raise VersionConflict("Goal plan review head changed")
        cur.execute(
            """SELECT count(*) AS n FROM conversation_turns WHERE user_id=%s AND instance_id=%s
               AND conversation_id=%s AND turn_id=ANY(%s) AND selection_generation=%s""",
            (who.user_id,cmd.instance_id,cmd.conversation_id,
             [cmd.evidence_turn_id,cmd.approval_turn_id],cmd.expected_generation))
        if cur.fetchone()["n"]!=2:
            raise PermissionDenied("Goal plan review approval generation changed")
        snapshot=_snapshot(cur,who,*prepared)
        encoded=_encode(snapshot)
        if not snapshot.reviewable or _digest(encoded)!=cmd.snapshot_sha256:
            raise VersionConflict("Goal plan evidence changed or requires reassessment")
        from .goal_recursive_workload import expansion_context
        pin=expansion_context(cur,who,prepared)[0] if cmd.decision=="ADDITIONAL_BRANCH_NEEDED" else None
        if pin!=cmd.expansion_context_sha256:
            raise VersionConflict("Goal expansion context changed or requires reassessment")
        if len(encoded)>48000:
            raise VersionConflict("Goal plan review exceeds evidence budget")
        row=dict(review_id=uuid4(),goal_id=cmd.goal_id,goal_version=goal["version"],
            review_revision=prior["review_revision"]+1 if prior else 1,
            previous_review_id=cmd.expected_previous_review_id,decision=cmd.decision,
            reason=cmd.reason,snapshot_sha256=cmd.snapshot_sha256,source_conversation_id=cmd.conversation_id,
            source_turn_id=cmd.evidence_turn_id,approval_turn_id=cmd.approval_turn_id,
            expansion_context_sha256=pin)
        event=_publish(cur,who,cmd.instance_id,"goal.plan.reviewed.v1",_payload(row),receipt)
        cur.execute(
            """INSERT INTO goal_plan_reviews(review_id,goal_id,user_id,instance_id,goal_version,
                 review_revision,previous_review_id,decision,reason,snapshot,snapshot_sha256,
                 source_conversation_id,source_turn_id,approval_turn_id,event_id)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (row["review_id"],cmd.goal_id,who.user_id,cmd.instance_id,goal["version"],
             row["review_revision"],row["previous_review_id"],cmd.decision,cmd.reason,encoded,
             cmd.snapshot_sha256,cmd.conversation_id,cmd.evidence_turn_id,cmd.approval_turn_id,event))
        lock_scope(cur,who.user_id,cmd.instance_id)
        require_command_source(cur,who,cmd)
        if _children(cur,who,cmd.instance_id,cmd.goal_id)!=prepared[2] or _encode(_snapshot(cur,who,*prepared))!=encoded:
            raise VersionConflict("Goal plan evidence changed before commit")
        if cmd.decision=="ADDITIONAL_BRANCH_NEEDED" and expansion_context(cur,who,prepared)[0]!=pin:
            raise VersionConflict("Goal expansion context changed before commit")
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=goal["version"],
            event_id=event,action="GOAL_PLAN_REVIEWED",entity_id=row["review_id"])
    return _command(connection,actor,command,"goal.plan.review.v1",apply)


def require_reviewed_gap(cur,actor,prepared,review_id,*,ignore_proposal_id=None):
    """Exact latest, current gap under caller's graph/Goal and Memory fences.

    Only exclude the very candidate being reviewed, not other pending work.
    """
    goal=prepared[0][0]
    from .goal_cycle_contracts import calendar_count_measure
    _,calendar_timezone=calendar_count_measure(goal["desired_outcome"],goal["success_criterion"])
    if calendar_timezone!="UTC":
        raise VersionConflict("reviewed Goal gap requires reassessment: local recurring planner owns occurrences")
    row=_latest(cur,goal)
    snapshot=_snapshot(cur,actor,*prepared,ignore_proposal_id=ignore_proposal_id)
    if (row is None or row["review_id"]!=review_id
        or row["decision"]!="ADDITIONAL_BRANCH_NEEDED"
        or not snapshot.additional_branch_candidate
        or not _current(cur,goal,row,snapshot,_encode(snapshot))):
        raise VersionConflict("reviewed Goal gap requires reassessment")
    from .goal_recursive_workload import require_expansion
    pin=require_expansion(cur,actor,prepared)
    if _review_context_pin(row)!=pin:
        raise VersionConflict("reviewed Goal gap workload context requires reassessment")
    return {"reason":row["reason"],
            "branches":[{"desired_outcome":b.desired_outcome,
                         "success_criterion":b.success_criterion,
                         "status":b.status,"contribution_state":b.contribution_state,
                         "planning_state":b.planning_state} for b in snapshot.branches]}
