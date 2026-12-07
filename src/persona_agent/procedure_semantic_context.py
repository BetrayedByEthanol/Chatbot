"""Procedure-owned bounded semantic projection of exact rendered private methods.

No new row locks after Goal/Memory; these are optimistic advisory reads, not
an admission transaction. All text is untrusted data. Caller holds the
selected persona and existing Goal/evidence read fences and rechecks the
full context after model inference.
"""
import hashlib
import json
from uuid import NAMESPACE_URL,uuid5

from .goal_plan_semantics import MAX_ITEMS,SemanticMethodStep,SemanticPlanItem
from .procedure_contribution import _selection,_selection_current,_latest,_required,_current
from .procedure_state import _definition,_render_plan
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import current,source_current


class MethodContextUnavailable(ValueError):
    def __init__(self,reason="PROCEDURE_CONTEXT_REQUIRED"):
        self.reason=reason
        super().__init__(reason)


def read_variant(cur,actor,instance_id,variant_id):
    # Do NOT take a variant or run lock under the Goal union. Revision and
    # progress owners have different lock order; compare monotonic pins.
    cur.execute(
        """SELECT * FROM personalized_procedures WHERE variant_id=%s
           AND user_id=%s AND instance_id=%s""",
        (variant_id,actor.user_id,instance_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("private method outside selected persona")
    return row


def _method_digest(steps):
    encoded=json.dumps([s.model_dump(mode="json") for s in steps],
                       sort_keys=True,separators=(",",":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _run_rows(cur,goal,remaining):
    cur.execute(
        """SELECT r.* FROM procedure_runs r JOIN personalized_procedures p
             ON p.variant_id=r.variant_id AND p.user_id=r.user_id AND p.instance_id=r.instance_id
           WHERE p.goal_id=%s AND p.user_id=%s AND p.instance_id=%s AND r.status<>'CANCELLED'
           ORDER BY r.run_id LIMIT %s""",
        (goal["goal_id"],goal["user_id"],goal["instance_id"],remaining+1))
    rows=cur.fetchall()
    if len(rows)>remaining:
        raise MethodContextUnavailable("CONTEXT_BUDGET")
    return rows


def _pins(rows):
    return tuple((r["run_id"],r["version"],r["status"],r["steps_sha256"]) for r in rows)


def _strategy(cur,goal,variant):
    cur.execute(
        """SELECT approach,source_conversation_id,source_turn_id FROM goal_strategies
           WHERE strategy_id=%s AND goal_id=%s AND user_id=%s AND instance_id=%s""",
        (variant["strategy_id"],goal["goal_id"],goal["user_id"],goal["instance_id"]))
    strategy=cur.fetchone()
    if strategy is None or not source_current(cur,goal["user_id"],goal["instance_id"],
            strategy["source_conversation_id"],strategy["source_turn_id"]):
        return None
    return strategy


def method_items(cur,actor,goal,variant,*,remaining,run=None,tasks=()):
    """Read materialized steps plus exact selection, revision and evidence.

    A current USER method without known blockers supports *advisory*
    feasibility, not verified resources or success. Unverified AGENT steps
    never acquire permission from a strategy, method, or model finding.
    """
    uid,iid=goal["user_id"],goal["instance_id"]
    revision=variant["current_revision"]
    if variant["goal_id"]!=goal["goal_id"] or not variant["strategy_id"]:
        raise MethodContextUnavailable()
    selection=_selection(cur,variant)
    if not _selection_current(cur,variant,selection) or not current(
            cur,uid,iid,"variant",variant["variant_id"],revision):
        raise MethodContextUnavailable()
    strategy=_strategy(cur,goal,variant)
    if strategy is None:
        raise MethodContextUnavailable()
    cur.execute(
        """SELECT * FROM personalized_procedure_revisions WHERE variant_id=%s
           AND revision=%s AND user_id=%s AND instance_id=%s""",
        (variant["variant_id"],revision,uid,iid))
    record=cur.fetchone()
    if record is None:
        raise MethodContextUnavailable()
    definition=_definition(cur,variant["template_id"],record["template_version"],variant["persona_id"])
    # Do not infer the feasibility of a composed child method from only
    # the enclosing template's preconditions. Its separate applicability
    # and constraints need a subsequent bounded context extension.
    if definition.components:
        raise MethodContextUnavailable()
    steps,_=_render_plan(cur,definition,variant["persona_id"],record["parameters"],
                        record["step_text_overrides"],record["adaptation_reason"])
    if not steps or len(steps)>remaining:
        raise MethodContextUnavailable("CONTEXT_BUDGET")
    digest=_method_digest(steps)
    review=_latest(cur,variant) if _required(variant) else None
    review_id=review["review_id"] if review else None
    review_state=("NOT_REQUIRED" if not _required(variant)
        else "CURRENT" if _current(cur,variant,goal,selection,review)
        else "REASSESSMENT_REQUIRED" if review else "UNREVIEWED")
    actual={}
    common_blockers=[]
    if run is not None:
        # Historical runs remain readable in their owner. Do not silently
        # substitute a newer method or unresolved runtime path in advice.
        if (run["variant_revision"]!=revision or run["template_id"]!=variant["template_id"]
            or run["template_version"]!=record["template_version"]
            or run["steps_sha256"]!=digest or run["runtime_optional_step_id"] is not None
            or not current(cur,uid,iid,"run",run["run_id"])):
            raise MethodContextUnavailable()
        if run["status"] not in ("ACTIVE","USER_CONFIRMED"):
            common_blockers.append("RUN_NOT_READY")
        if run["task_id"] is not None:
            task=next((t for t in tasks if t.task_id==run["task_id"]),None)
            if task is None or task.goal_id!=goal["goal_id"]:
                raise MethodContextUnavailable()
            if not task.actionable and not (task.effective_completion and run["status"]=="USER_CONFIRMED"):
                common_blockers.append("LINKED_TASK_NOT_READY")
        cur.execute(
            """SELECT s.*,e.source_quote,e.detail,
                      (s.last_step_event_id IS NULL OR
                       workflow_step_event_current(s.user_id,s.instance_id,s.last_step_event_id)) AS evidence_current
               FROM procedure_run_steps s LEFT JOIN procedure_run_step_events e
                 ON e.step_event_id=s.last_step_event_id AND e.user_id=s.user_id AND e.instance_id=s.instance_id
                 AND e.run_id=s.run_id AND e.step_id=s.step_id
               WHERE s.run_id=%s AND s.user_id=%s AND s.instance_id=%s
               ORDER BY s.position LIMIT %s""",
            (run["run_id"],uid,iid,remaining+1))
        rows=cur.fetchall()
        if len(rows)!=len(steps):
            raise MethodContextUnavailable()
        for index,(row,step) in enumerate(zip(rows,steps),1):
            if (row["position"]!=index or not row["evidence_current"]
                or (row["last_step_event_id"] is None and row["status"]!="NOT_STARTED")
                or any(row[k]!=getattr(step,k) for k in ("step_id","instruction","success_test","executor","capability"))):
                raise MethodContextUnavailable()
            actual[step.step_id]=row
    optional=definition.runtime_optional_step
    if optional is not None:
        common_blockers.append("RUNTIME_BRANCH_UNRESOLVED")
    items=[]
    first_outstanding=next((step.step_id for step in steps
                            if step.step_id not in actual
                            or actual[step.step_id]["status"] not in ("USER_CONFIRMED","VERIFIED")),None)
    for position,step in enumerate(steps,1):
        row=actual.get(step.step_id)
        status=row["status"] if row is not None else "DEFINED"
        blockers=list(common_blockers)
        if status not in ("DEFINED","NOT_STARTED","INSTRUCTED","ATTEMPTED","USER_CONFIRMED","VERIFIED"):
            blockers.append("STEP_REQUIRES_REVIEW")
        if step.executor=="AGENT" and status!="VERIFIED":
            blockers.append("AGENT_PERMISSION_NOT_ESTABLISHED")
        if step.executor=="AGENT" and review_state in ("UNREVIEWED","REASSESSMENT_REQUIRED"):
            blockers.append("METHOD_CONTRIBUTION_REVIEW")
        meta=SemanticMethodStep(variant_id=variant["variant_id"],variant_revision=revision,
            template_id=variant["template_id"],template_version=record["template_version"],
            goal_version=goal["version"],strategy_id=variant["strategy_id"],
            selection_id=selection["selection_id"],contribution_review_id=review_id,
            reviewed_report_id=review["reviewed_report_id"] if review else None,
            contribution_state=review_state,intended_contribution=variant["intended_contribution"],
            strategy_approach=strategy["approach"],title=definition.title,purpose=definition.purpose,
            applicability=definition.applicability,limitations=definition.limitations,
            preconditions=definition.preconditions,success_tests=definition.success_tests,
            method_sha256=digest,step_id=step.step_id,position=position,
            run_id=run["run_id"] if run else None,run_version=run["version"] if run else None,
            run_status=run["status"] if run else None,task_id=run["task_id"] if run else None,
            step_version=row["version"] if row else None,
            last_step_event_id=row["last_step_event_id"] if row else None,
            user_reported_quote=row["source_quote"] if row and step.executor=="USER" else None,
            reported_detail=row["detail"] if row and step.executor=="USER" else None,
            capability=step.capability,optional_question=optional.question if optional else None)
        identity=run["run_id"] if run else variant["variant_id"]
        items.append(SemanticPlanItem(kind="PROCEDURE_STEP",
            entity_id=uuid5(NAMESPACE_URL,f"procedure-semantic/{identity}/{revision}/{step.step_id}"),
            parent_goal_id=goal["goal_id"],description=step.instruction,criterion=step.success_test,
            parent_outcome=goal["desired_outcome"],parent_criterion=goal["success_criterion"],
            executor=step.executor,status=status,blockers=tuple(blockers),method=meta,
            actionable=not blockers and run is not None and run["status"]=="ACTIVE"
                       and step.step_id==first_outstanding
                       and status in ("NOT_STARTED","INSTRUCTED","ATTEMPTED"),
            effective_completion=status in ("USER_CONFIRMED","VERIFIED")))
    # Optimistic within-read fence: never build a hybrid revision/review
    # context across independently committed owner changes.
    after=read_variant(cur,actor,iid,variant["variant_id"])
    latest=_latest(cur,after) if _required(after) else None
    if (after["current_revision"]!=revision or (latest["review_id"] if latest else None)!=review_id):
        raise VersionConflict("procedure method context changed")
    return tuple(items)


def linked_method_items(cur,actor,goal,*,remaining,tasks):
    rows=_run_rows(cur,goal,remaining)
    if not rows:
        raise VersionConflict("linked procedure work changed")
    items=[]
    for run in rows:
        variant=read_variant(cur,actor,goal["instance_id"],run["variant_id"])
        items.extend(method_items(cur,actor,goal,variant,remaining=remaining-len(items),
                                  run=run,tasks=tasks))
    if _pins(_run_rows(cur,goal,remaining))!=_pins(rows):
        raise VersionConflict("procedure run context changed")
    return tuple(items)


def procedure_work_pin(cur,actor,goal,*,remaining):
    """Bounded structural fingerprint for exact Goal coverage approval.

    Not a feasibility finding. Reuse existing currentness predicates and
    immutable run/version identities; no run/variant locks after Goal.
    The Goal owner repeats this pin at the existing commit fence.
    """
    try:
        rows=_run_rows(cur,goal,min(remaining,MAX_ITEMS))
    except MethodContextUnavailable as exc:
        raise VersionConflict("Goal planning Procedure review budget exceeded") from exc
    if not rows:
        raise VersionConflict("linked procedure work changed")
    uid,iid=goal["user_id"],goal["instance_id"]
    pins=[]
    variants={}
    for run in rows:
        variant_id=run["variant_id"]
        if variant_id not in variants:
            variant=read_variant(cur,actor,iid,variant_id)
            selection=_selection(cur,variant)
            review=_latest(cur,variant) if _required(variant) else None
            variants[variant_id]=dict(variant_id=str(variant_id),
                current_revision=variant["current_revision"],
                variant_evidence_current=current(cur,uid,iid,"variant",variant_id,
                                                 variant["current_revision"]),
                selection_id=str(selection["selection_id"]) if selection else None,
                selection_current=_selection_current(cur,variant,selection),
                strategy_source_current=_strategy(cur,goal,variant) is not None,
                review_id=str(review["review_id"]) if review else None,
                review_current=_current(cur,variant,goal,selection,review) if _required(variant) else None)
        pins.append(dict(run_id=str(run["run_id"]),run_version=run["version"],
            status=run["status"],steps_sha256=run["steps_sha256"],
            variant_revision=run["variant_revision"],
            task_id=str(run["task_id"]) if run["task_id"] else None,
            evidence_current=current(cur,uid,iid,"run",run["run_id"]),
            **variants[variant_id]))
    try:
        fresh=_run_rows(cur,goal,min(remaining,MAX_ITEMS))
    except MethodContextUnavailable as exc:
        raise VersionConflict("Goal planning Procedure review budget exceeded") from exc
    if _pins(fresh)!=_pins(rows):
        raise VersionConflict("procedure run context changed")
    # Compare heads too, without acquiring the variant's earlier lock.
    for variant_id,before in variants.items():
        variant=read_variant(cur,actor,iid,variant_id)
        review=_latest(cur,variant) if _required(variant) else None
        if (variant["current_revision"]!=before["current_revision"]
            or (str(review["review_id"]) if review else None)!=before["review_id"]):
            raise VersionConflict("procedure method context changed")
    encoded=json.dumps(pins,sort_keys=True,separators=(",",":"))
    return hashlib.sha256(encoded.encode()).hexdigest(),len(rows)
