"""Explicit, read-only contextual Goal plan advice on exact owner evidence.

No new ordinary-turn inference, background job, grant or authoritative model
decision. Existing ReviewGoalPlanCommand is the independent approval boundary.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field
from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_state import _selected
from .goal_planning import _prepare,_snapshot,_latest,_encode,_digest
from .goal_plan_semantics import (
    MAX_ITEMS,MAX_CONTEXT_CHARS,Recommendation,SemanticPlanItem,SemanticPlanReport,
    SemanticPlanContext,SemanticPlanFinding,SemanticGoalContext,SemanticTaskConstraints,SemanticGoalPriority,
    encode_context,context_digest,evaluate_context,
)
from .operation_contracts import require_idle
from .runtime import VersionConflict
from .workflow_evidence import lock_scope
from .goal_workload import WorkloadComparison,root_estimate
from .goal_local_feasibility import LocalPlanningAssessment,PlanningMaturity,assess_local,maturity
from .goal_recursive_workload import RecursiveWorkload,project as project_recursive_workload


class AssessGoalPlanCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    instance_id:UUID
    goal_id:UUID
    expected_generation:int=Field(ge=1)
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    expected_previous_review_id:UUID|None=None


class GoalPlanAdvice(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int
    snapshot_sha256:str
    latest_review_id:UUID|None
    context_sha256:str|None=None
    model_id:str|None=None
    finding:SemanticPlanFinding|None=None
    workload:WorkloadComparison|None=None
    recursive_workload:RecursiveWorkload|None=None
    maturity:PlanningMaturity|None=None
    local_assessment:LocalPlanningAssessment|None=None
    model_reported_measurability:Literal["UNASSESSED","NO_ITEMS","ALL_ITEMS_MEASURABLE","REVIEW_REQUIRED"]="UNASSESSED"
    practical_feasibility_established:Literal[False]=False
    recommendation:Recommendation
    reason_code:Literal["MODEL_ADVICE","OWNER_STOP","PROCEDURE_CONTEXT_REQUIRED",
                        "TASK_CONTEXT_UNRESOLVED","CONTEXT_BUDGET","CONTEXTUAL_STOP"]
    parent_outcome_assessed:Literal[False]=False
    dispatch_authorized:Literal[False]=False
    approval_required:Literal[True]=True


def _feasible_tasks(tasks):
    """Conservative path through known USER dependencies, no new authority."""
    feasible={t.task_id for t in tasks if t.effective_completion or t.actionable}
    waiting={t.task_id:t for t in tasks
             if t.executor=="USER" and t.status=="PLANNED" and not t.needs_reassessment
             and t.blockers==("PREREQUISITE_NOT_CONFIRMED",) and t.unmet_dependencies}
    # Each iteration grows a bounded set; unknown/blocked dependencies stay out.
    for _ in range(len(waiting)):
        new={key for key,t in waiting.items() if set(t.unmet_dependencies)<=feasible}
        if new<=feasible:
            break
        feasible.update(new)
    return len(feasible)==len(tasks)


def _goal_context(cur,goal):
    # Reuse the Strategy owner's currentness rule, including source
    # withdrawal and research suitability. Never fall back to an old choice.
    from .strategy_effectiveness import _selection_current
    cur.execute(
        """SELECT s.*,g.approach FROM goal_strategy_selections s
           JOIN goal_strategies g ON g.goal_id=s.goal_id
             AND g.strategy_id=s.strategy_id AND g.user_id=s.user_id
             AND g.instance_id=s.instance_id
           WHERE s.goal_id=%s AND s.user_id=%s AND s.instance_id=%s
           ORDER BY s.goal_version DESC LIMIT 1""",
        (goal["goal_id"],goal["user_id"],goal["instance_id"]))
    selection=cur.fetchone()
    current=selection is not None and _selection_current(cur,goal,selection)
    return SemanticGoalContext(
        goal_id=goal["goal_id"],parent_goal_id=goal["parent_goal_id"],
        goal_version=goal["version"],horizon=goal["horizon"],
        status=goal["status"],creation_authority=goal["creation_authority"],
        target_at=goal["target_at"],evaluation_start_at=goal["evaluation_start_at"],
        evaluation_end_at=goal["evaluation_end_at"],
        selection_id=selection["selection_id"] if selection else None,
        strategy_id=selection["strategy_id"] if selection else None,
        strategy_state=("NOT_SELECTED" if selection is None else
                        "CURRENT" if current else "REASSESSMENT_REQUIRED"),
        strategy_approach=selection["approach"] if current else None)


def _workload(cur,actor,instance_id,root,goals,goal_contexts,planning_inputs,inventory,*,now):
    """Compare exact windowed USER estimates across independently approved roots.

    No locks acquired here: preparation already owns the graph and sorted
    Goal fences, and the caller owns the late Memory fence.
    """
    budget=next((p for p in planning_inputs if p.kind=="AVAILABILITY"),None)
    if budget is None or budget.value is None:
        return None
    from .goal_planning_inputs import project_planning_inputs
    from .goal_outcome import _goal_source_current
    window=budget.value.budget.window
    fields=dict(assessed_root_id=root,budget_event_id=budget.event_id,
                budget_state=budget.state,window=window,
                available_minutes=budget.value.budget.available_minutes)
    ids=inventory.get("root_ids")
    if ids is None:
        return WorkloadComparison(**fields,roots=(),inventory_limited=True)
    if root not in ids:
        raise VersionConflict("assessed root missing from cross-goal inventory")
    # Keep the cross-root aggregate separate from detailed subtree input.
    # Only current committed roots need selected-strategy effort lookup.
    pursuits={p.subject_id:p for p in project_planning_inputs(
        cur,actor,instance_id,[("PURSUIT",gid) for gid in ids],now=now)}
    by_id={g.goal_id:g for g in goal_contexts}
    origins={}
    selections={}
    for gid in ids:
        goal=goals[gid]
        origins[gid]=_goal_source_current(cur,goal)
        p=pursuits.get(gid)
        if (goal["status"]=="ACTIVE" and origins[gid] and p is not None
            and p.state=="CURRENT" and p.value.commitment=="COMMITTED"):
            context=by_id.get(gid) or _goal_context(cur,goal)
            if context.strategy_state=="CURRENT":
                selections[gid]=context.selection_id
    estimates={p.subject_id:p for p in project_planning_inputs(cur,actor,instance_id,
                [("STRATEGY_EFFORT",sid) for sid in selections.values()],now=now)}
    roots=tuple(root_estimate(goal_id=gid,goal_version=goals[gid]["version"],
        title=goals[gid]["title"],active=goals[gid]["status"]=="ACTIVE",
        source_valid=origins[gid],pursuit=pursuits.get(gid),selection_id=selections.get(gid),
        effort=estimates.get(selections.get(gid)),window=window) for gid in ids)
    return WorkloadComparison(**fields,roots=roots)


def _context(cur,actor,command,snapshot,captured,goals,arbitration_rows,workload_inventory,*,now):
    # Traverse only current, active contribution edges reached by the existing
    # recursive snapshot. Retired/inactive siblings never become model evidence.
    nodes={snapshot.goal_id:(snapshot.desired_outcome,snapshot.success_criterion,
                             snapshot.latest_parent_report_id)}
    children={}
    items=[]
    pending=[snapshot.goal_id]
    for gid in pending:
        plan=captured["plans"].get(gid)
        children[gid]=[]
        if plan is None:
            continue
        for b in plan.branches:
            if b.status!="ACTIVE" or b.contribution_state=="RETIRED":
                continue
            if (b.alignment_reason!="VALIDATED" or b.contribution_state not in ("CURRENT","DELEGATED_CURRENT")
                or b.planning_state not in ("EXISTING_WORK_REVIEW","REVIEW_LEAF","REVIEW_SUBPLAN")):
                return None,"OWNER_STOP"
            nodes[b.goal_id]=(b.desired_outcome,b.success_criterion,b.latest_report_id)
            children[gid].append(b.goal_id)
            pending.append(b.goal_id)
            items.append(SemanticPlanItem(kind="BRANCH",entity_id=b.goal_id,parent_goal_id=gid,
                description=b.desired_outcome,criterion=b.success_criterion,
                parent_outcome=nodes[gid][0],parent_criterion=nodes[gid][1],status=b.status))
    tasks=[t for gid in nodes for t in captured["tasks"].get(gid,())]
    if len(items)+len(tasks)>MAX_ITEMS:
        return None,"CONTEXT_BUDGET"
    if any(t.needs_reassessment or "SOURCE_EVIDENCE_REQUIRES_REASSESSMENT" in t.blockers for t in tasks):
        return None,"TASK_CONTEXT_UNRESOLVED"
    if not _feasible_tasks(tasks):
        return None,"TASK_CONTEXT_UNRESOLVED"
    for t in tasks:
        items.append(SemanticPlanItem(kind="TASK",entity_id=t.task_id,parent_goal_id=t.goal_id,
            description=t.action_description,criterion=t.completion_criterion,
            parent_outcome=nodes[t.goal_id][0],parent_criterion=nodes[t.goal_id][1],
            executor=t.executor,status=t.status,evidence_requirement=t.evidence_requirement,
            actionable=t.actionable,effective_completion=t.effective_completion,
            independently_verified=t.independently_verified,blockers=t.blockers,
            unmet_dependencies=t.unmet_dependencies,
            task_constraints=SemanticTaskConstraints(deadline=t.deadline,
                preferred_over=t.preferred_over,run_after=t.run_after,
                exclusive_only=t.exclusive_only,prerequisite_ids=t.prerequisite_ids,
                recurring_window=t.recurring_window)))
    from .procedure_semantic_context import linked_method_items,MethodContextUnavailable
    methods={}
    for gid in nodes:
        if not captured["procedures"].get(gid):
            continue
        try:
            methods[gid]=linked_method_items(cur,actor,goals[gid],
                remaining=MAX_ITEMS-len(items),tasks=tasks)
        except MethodContextUnavailable as exc:
            return None,exc.reason
        items.extend(methods[gid])
    reports=[]
    for gid,(_,_,report_id) in nodes.items():
        if report_id is None:
            continue
        cur.execute(
            """SELECT evidence_kind,source_quote FROM goal_evidence
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s AND evidence_id=%s""",
            (gid,actor.user_id,command.instance_id,report_id))
        report=cur.fetchone()
        if report is None:
            raise VersionConflict("semantic planning report changed")
        reports.append(SemanticPlanReport(goal_id=gid,evidence_id=report_id,
            kind=report["evidence_kind"],user_reported_quote=report["source_quote"]))
    # Only bounded actual work can support advisory coverage. The model
    # still needs to judge contribution, and owner blockers veto positives.
    coverage=bool(tasks or methods) and all(
        captured["tasks"].get(gid) or methods.get(gid)
        for gid in nodes if not children[gid])
    # Include the requested subtree and its actual ancestry, not unrelated
    # dependency roots. All rows are already fenced by _prepare.
    context_ids=list(nodes)
    ancestor=goals[snapshot.goal_id]["parent_goal_id"]
    while ancestor is not None:
        context_ids.append(ancestor)
        ancestor=goals[ancestor]["parent_goal_id"]
    goal_contexts=tuple(_goal_context(cur,goals[gid]) for gid in context_ids)
    if any(g.strategy_state=="REASSESSMENT_REQUIRED" for g in goal_contexts):
        return None,"OWNER_STOP"
    from .goal_arbitration import _project_rows
    root=context_ids[-1] if len(context_ids)>len(nodes) else snapshot.goal_id
    priorities=[]
    for view in _project_rows(cur,actor,command.instance_id,arbitration_rows,locked_goals=goals):
        other=view.other_goal_id if view.goal_id==root else view.goal_id
        priorities.append(SemanticGoalPriority(arbitration=view,competing_goal_id=other,
            competing_outcome=goals[other]["desired_outcome"],
            competing_criterion=goals[other]["success_criterion"]))
    # Reuse the same graph and Memory fences; no new model call or state
    # mutation. Only exact assessed subjects enter this bounded input view.
    from .goal_planning_inputs import project_planning_inputs
    subjects=[("AVAILABILITY",command.instance_id)]
    subjects.extend(("PURSUIT",g.goal_id) for g in goal_contexts)
    subjects.extend(("STRATEGY_EFFORT",g.selection_id) for g in goal_contexts
                    if g.strategy_state=="CURRENT")
    subjects.extend(("TASK_EFFORT",t.task_id) for t in tasks)
    planning_inputs=project_planning_inputs(cur,actor,command.instance_id,subjects,now=now)
    workload=_workload(cur,actor,command.instance_id,root,goals,goal_contexts,planning_inputs,workload_inventory,now=now)
    budget=next((p for p in planning_inputs if p.kind=="AVAILABILITY"),None)
    recursive=project_recursive_workload(cur,actor,command.instance_id,root,goals,budget,
        workload_inventory.get("root_ids"),workload_inventory.get("recursive_ids"),now=now)
    context=SemanticPlanContext(goal_id=snapshot.goal_id,desired_outcome=snapshot.desired_outcome,
        success_criterion=snapshot.success_criterion,next_review=snapshot.next_review,
        additional_branch_candidate=snapshot.additional_branch_candidate,
        coverage_supported=coverage,items=tuple(items),reports=tuple(reports),
        goal_contexts=goal_contexts,goal_priorities=tuple(priorities),
        planning_inputs=planning_inputs,workload=workload,recursive_workload=recursive,maturity=maturity(snapshot))
    context=context.model_copy(update={"local_assessment":assess_local(context,now=now)})
    if len(encode_context(context))>MAX_CONTEXT_CHARS:
        return None,"CONTEXT_BUDGET"
    return context,"MODEL_ADVICE"


def _read(connection,actor,command):
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _selected(cur,actor,command)
        if actor.application_session_id is not None:
            from .application_auth import check_application_actor
            check_application_actor(cur,actor,command.instance_id,command.expected_generation)
        cur.execute("SELECT presence_revision FROM persona_selection WHERE user_id=%s",(actor.user_id,))
        presence=cur.fetchone()["presence_revision"]
        arbitration_rows=[]
        workload_inventory={}
        prepared=_prepare(cur,actor,command.instance_id,command.goal_id,write=False,
                          arbitration_rows=arbitration_rows,workload_inventory=workload_inventory)
        lock_scope(cur,actor.user_id,command.instance_id)
        from .goal_planning_inputs import _now
        now=_now(cur)
        captured={"tasks":{},"plans":{},"procedures":{}}
        snapshot=_snapshot(cur,actor,*prepared,context=captured,now=now)
        digest=_digest(_encode(snapshot))
        row=_latest(cur,prepared[0][0])
        latest=row["review_id"] if row else None
        if digest!=command.snapshot_sha256 or latest!=command.expected_previous_review_id:
            raise VersionConflict("semantic planning snapshot or review head changed")
        base=dict(goal_id=snapshot.goal_id,goal_version=snapshot.goal_version,
                  snapshot_sha256=digest,latest_review_id=latest,maturity=maturity(snapshot))
        if not snapshot.reviewable:
            return base,None,"OWNER_STOP",presence
        context,reason=_context(cur,actor,command,snapshot,captured,prepared[1],arbitration_rows,
                                workload_inventory,now=now)
        return base,context,reason,presence


def assess_goal_plan(connection,actor,command:AssessGoalPlanCommand,gateway):
    """Explicit trusted USER request. Snapshot and final recheck are short reads."""
    require_idle(connection)
    _require_actor(actor)
    if type(command) is not AssessGoalPlanCommand:
        raise TypeError("expected validated semantic planning request")
    base,context,reason,presence=_read(connection,actor,command)
    if context is None:
        return GoalPlanAdvice(**base,reason_code=reason,recommendation="NEEDS_CLARIFICATION")
    # Explicit deferral of the assessed Goal or an actual ancestor is
    # already an adequate answer. Do not spend inference or pressure the
    # user to justify the decision. Independent branches remain reviewable.
    if context.local_assessment.disposition=="DEFER_PURSUIT":
        return GoalPlanAdvice(**base,reason_code="CONTEXTUAL_STOP",
            recommendation="NEEDS_CLARIFICATION",context_sha256=context_digest(context),
            workload=context.workload,recursive_workload=context.recursive_workload,
            local_assessment=context.local_assessment)
    require_idle(connection)
    model_id,finding,recommendation=evaluate_context(context,gateway)
    require_idle(connection)
    after,current,current_reason,current_presence=_read(connection,actor,command)
    if (after!=base or current is None or current_reason!=reason or current_presence!=presence
        or context_digest(current)!=context_digest(context)):
        raise VersionConflict("semantic planning context changed during inference")
    return GoalPlanAdvice(**base,context_sha256=context_digest(context),model_id=model_id,
        finding=finding,recommendation=recommendation,reason_code="MODEL_ADVICE",workload=context.workload,
        recursive_workload=context.recursive_workload,local_assessment=context.local_assessment,
        model_reported_measurability=("NO_ITEMS" if not finding.findings else
            "ALL_ITEMS_MEASURABLE" if all(f.measurable for f in finding.findings) else "REVIEW_REQUIRED"))
