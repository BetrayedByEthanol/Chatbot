"""Explicit Foreground assessment of a current linked private method revision.

Uses the same bounded semantic engine as Goal plan advice, before a run
exists. Its result is not persisted as an approval or execution grant.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field
from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_alignment import goal_alignment
from .goal_contribution import _pins_current
from .goal_dependency_readiness import _project_readiness
from .goal_planning import _prepare
from .goal_plan_semantics import (MAX_ITEMS,MAX_CONTEXT_CHARS,SemanticPlanContext,
    SemanticPlanReport,SemanticPlanFinding,encode_context,context_digest,evaluate_context)
from .goal_state import _selected
from .operation_contracts import require_idle
from .procedure_contribution import _selection,_latest,_required
from .procedure_obstacle_context import obstacle_context,obstacle_digest,latest_relevant_report
from .procedure_semantic_context import read_variant,method_items,MethodContextUnavailable
from .runtime import VersionConflict
from .workflow_evidence import lock_scope


class AssessProcedureMethodCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    instance_id:UUID
    expected_generation:int=Field(ge=1)
    variant_id:UUID
    expected_revision:int=Field(ge=1)
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    selection_id:UUID
    expected_previous_review_id:UUID|None=None


class ProcedureMethodAdvice(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    variant_id:UUID
    revision:int
    goal_id:UUID
    goal_version:int
    selection_id:UUID
    latest_review_id:UUID|None
    context_sha256:str|None=None
    obstacle_context_sha256:str|None=None
    model_id:str|None=None
    finding:SemanticPlanFinding|None=None
    recommendation:Literal["SUITABLE_FOR_REVIEW","NEEDS_CLARIFICATION"]
    reason_code:Literal["MODEL_ADVICE","OWNER_STOP","PROCEDURE_CONTEXT_REQUIRED","CONTEXT_BUDGET"]
    approval_required:Literal[True]=True
    dispatch_authorized:Literal[False]=False
    parent_outcome_assessed:Literal[False]=False


def _read(connection,actor,command):
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        return _read_locked(cur,actor,command)


def _read_locked(cur,actor,command):
    _selected(cur,actor,command)
    if actor.application_session_id is not None:
        from .application_auth import check_application_actor
        check_application_actor(cur,actor,command.instance_id,command.expected_generation)
    cur.execute("SELECT presence_revision FROM persona_selection WHERE user_id=%s",(actor.user_id,))
    presence=cur.fetchone()["presence_revision"]
    variant=read_variant(cur,actor,command.instance_id,command.variant_id)
    if variant["goal_id"]!=command.goal_id or variant["current_revision"]!=command.expected_revision:
        raise VersionConflict("procedure method revision or Goal changed")
    prepared=_prepare(cur,actor,command.instance_id,command.goal_id,write=False,include_subtree=False)
    lineage,goals,_,(root,edges,prerequisites,_)=prepared
    goal=lineage[0]
    if goal["version"]!=command.expected_goal_version:
        raise VersionConflict("procedure method Goal changed")
    lock_scope(cur,actor.user_id,command.instance_id)
    variant=read_variant(cur,actor,command.instance_id,command.variant_id)
    selection=_selection(cur,variant)
    review=_latest(cur,variant) if _required(variant) else None
    review_id=review["review_id"] if review else None
    if (variant["current_revision"]!=command.expected_revision
        or selection is None or selection["selection_id"]!=command.selection_id
        or review_id!=command.expected_previous_review_id):
        raise VersionConflict("procedure method selection, revision or review head changed")
    base=dict(variant_id=command.variant_id,revision=command.expected_revision,
              goal_id=command.goal_id,goal_version=goal["version"],
              selection_id=command.selection_id,latest_review_id=review_id)
    dependency=_project_readiness(cur,actor,root,edges,prerequisites,goals)
    if (goal_alignment(cur,actor.user_id,command.instance_id,goal["goal_id"])[0]!="ELIGIBLE"
        or dependency.state not in ("NO_PREREQUISITES","SATISFIED")):
        return base,None,"OWNER_STOP",presence
    obstacles=obstacle_context(cur,goal,variant)
    base["obstacle_context_sha256"]=obstacle_digest(obstacles)
    if obstacles is None:
        return base,None,"CONTEXT_BUDGET",presence
    # Do not send withdrawn evidence to the model or infer resolution.
    if any(not item.source_current or item.scope=="UNRESOLVED_SCOPE" for item in obstacles):
        return base,None,"OWNER_STOP",presence
    reports=tuple(SemanticPlanReport(goal_id=goal["goal_id"],evidence_id=item.evidence_id,
        kind="OBSTACLE",user_reported_quote=item.user_reported_quote) for item in obstacles)
    report_id=latest_relevant_report(cur,goal,obstacles,goal["version"])
    if report_id is not None and report_id not in {r.evidence_id for r in reports}:
        if not _pins_current(cur,goal,(report_id,),require_latest=False):
            return base,None,"OWNER_STOP",presence
        cur.execute(
            """SELECT evidence_kind,source_quote FROM goal_evidence WHERE evidence_id=%s
               AND goal_id=%s AND user_id=%s AND instance_id=%s""",
            (report_id,goal["goal_id"],actor.user_id,command.instance_id))
        report=cur.fetchone()
        if report is None:
            raise VersionConflict("procedure method report changed")
        reports=reports+(SemanticPlanReport(goal_id=goal["goal_id"],evidence_id=report_id,
            kind=report["evidence_kind"],user_reported_quote=report["source_quote"]),)
    try:
        items=method_items(cur,actor,goal,variant,remaining=MAX_ITEMS)
    except MethodContextUnavailable as exc:
        return base,None,exc.reason,presence
    context=SemanticPlanContext(goal_id=goal["goal_id"],desired_outcome=goal["desired_outcome"],
        success_criterion=goal["success_criterion"],next_review="METHOD_REVIEW",
        assessment_scope="METHOD",additional_branch_candidate=False,
        coverage_supported=not any(i.blockers for i in items),items=items,reports=reports)
    if len(encode_context(context))>MAX_CONTEXT_CHARS:
        return base,None,"CONTEXT_BUDGET",presence
    return base,context,"MODEL_ADVICE",presence


def assess_procedure_method(connection,actor,command:AssessProcedureMethodCommand,gateway):
    require_idle(connection)
    _require_actor(actor)
    if type(command) is not AssessProcedureMethodCommand:
        raise TypeError("expected validated Procedure method assessment")
    base,context,reason,presence=_read(connection,actor,command)
    if context is None:
        return ProcedureMethodAdvice(**base,reason_code=reason,recommendation="NEEDS_CLARIFICATION")
    require_idle(connection)
    from .runtime_model_routing import bind_review
    from .model_registry_contracts import Workload
    def guard(cur):
        fresh_base,fresh,fresh_reason,fresh_presence=_read_locked(cur,actor,command)
        if (fresh_base!=base or fresh is None or fresh_reason!=reason or fresh_presence!=presence
            or context_digest(fresh)!=context_digest(context)):
            raise VersionConflict("advice input changed before registered dispatch")
    active_gateway=bind_review(connection,gateway,actor,command,guard,
                               workload=Workload.PROCEDURE_ADVICE,source_id=command.variant_id)
    model_id,finding,recommendation=evaluate_context(context,active_gateway)
    require_idle(connection)
    after,fresh,fresh_reason,fresh_presence=_read(connection,actor,command)
    if (after!=base or fresh is None or fresh_reason!=reason or fresh_presence!=presence
        or context_digest(fresh)!=context_digest(context)):
        raise VersionConflict("procedure method context changed during inference")
    return ProcedureMethodAdvice(**base,context_sha256=context_digest(context),
        model_id=model_id,finding=finding,reason_code="MODEL_ADVICE",
        recommendation="SUITABLE_FOR_REVIEW" if recommendation=="SUFFICIENT_FOR_NOW"
                       else "NEEDS_CLARIFICATION")
