"""Procedure-owned bounded semantic projection of exact rendered methods.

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
from .procedure_task_contribution import task_method_planning_state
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


# Both independently owned bindings are part of Goal work. The two
# scoped single-row joins naturally deduplicate a dual-bound run.
# Keep noncancelled historical runs visible, even if a Task is no longer
# in its current planning window. Never silently omit unsupported work.
GOAL_RUN_BINDINGS="""FROM procedure_runs r
    LEFT JOIN personalized_procedures p
      ON p.variant_id=r.variant_id AND p.user_id=r.user_id AND p.instance_id=r.instance_id
    LEFT JOIN goal_tasks t
      ON t.task_id=r.task_id AND t.user_id=r.user_id AND t.instance_id=r.instance_id"""


def _run_rows(cur,goal,remaining):
    cur.execute(
        f"""SELECT r.*,p.goal_id AS variant_goal_id,t.goal_id AS task_goal_id
           {GOAL_RUN_BINDINGS}
           WHERE r.user_id=%s AND r.instance_id=%s
             AND (p.goal_id=%s OR t.goal_id=%s) AND r.status<>'CANCELLED'
           ORDER BY r.run_id LIMIT %s""",
        (goal["user_id"],goal["instance_id"],goal["goal_id"],goal["goal_id"],remaining+1))
    rows=cur.fetchall()
    if len(rows)>remaining:
        raise MethodContextUnavailable("CONTEXT_BUDGET")
    return rows


def _pins(rows):
    return tuple((r["run_id"],r["version"],r["status"],r["steps_sha256"],
                  r["task_id"],r["task_goal_id"],r["variant_id"],r["variant_goal_id"])
                 for r in rows)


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


def _step_rows(cur,run,remaining):
    cur.execute(
        """SELECT s.*,e.source_quote,e.detail,
                  (s.last_step_event_id IS NULL OR
                   workflow_step_event_current(s.user_id,s.instance_id,s.last_step_event_id)) AS evidence_current
           FROM procedure_run_steps s LEFT JOIN procedure_run_step_events e
             ON e.step_event_id=s.last_step_event_id AND e.user_id=s.user_id AND e.instance_id=s.instance_id
             AND e.run_id=s.run_id AND e.step_id=s.step_id
           WHERE s.run_id=%s AND s.user_id=%s AND s.instance_id=%s
           ORDER BY s.position LIMIT %s""",
        (run["run_id"],run["user_id"],run["instance_id"],remaining+1))
    rows=cur.fetchall()
    if len(rows)>remaining:
        raise MethodContextUnavailable("CONTEXT_BUDGET")
    return rows


def _shared_steps(definition,rows):
    """Use the immutable approved materialized run, not template placeholders.

    The original shared command parameters are not persisted as a separate
    parameter object. Check the actual step identity/order, executor and
    capability against the pinned definition and the rendered digest below.
    No reconstruction of a guessed parameter or newer template version.
    """
    by_id={s.step_id:s for s in definition.steps}
    selected={r["step_id"] for r in rows}
    if ([s.step_id for s in definition.steps if s.step_id in selected]!=
            [r["step_id"] for r in rows]
        or any(s.step_id not in selected and s.step_id not in definition.step_conditions
               for s in definition.steps)):
        raise MethodContextUnavailable()
    steps=[]
    for row in rows:
        step=by_id[row["step_id"]]
        if (row["executor"],row["capability"])!=(step.executor,step.capability):
            raise MethodContextUnavailable()
        # Owner render_plan also uses model_copy after enforcing the wider
        # materialized text bounds. DB run rows have those exact constraints.
        steps.append(step.model_copy(update={"instruction":row["instruction"],
                                             "success_test":row["success_test"]}))
    return tuple(steps)


def method_items(cur,actor,goal,variant,*,remaining,run=None,tasks=()):
    """Project exact current method, with no synthetic Goal or Strategy link.

    A Task-bound shared/standalone method may be reviewed only through its
    actual Task binding. If a selected Goal strategy exists but the method
    has no corresponding private link, abstain rather than assume alignment.
    Two distinct Goal bindings also abstain; neither becomes the other's
    contribution proof. No permissions follow from any advisory finding.
    """
    uid,iid=goal["user_id"],goal["instance_id"]
    gid=goal["goal_id"]
    if run is not None and (run["variant_goal_id"] not in (None,gid)
                            or run["task_goal_id"] not in (None,gid)):
        raise MethodContextUnavailable()
    linked=variant is not None and variant["goal_id"] is not None
    if linked:
        if variant["goal_id"]!=gid or not variant["strategy_id"]:
            raise MethodContextUnavailable()
        selection=_selection(cur,variant)
        if not _selection_current(cur,variant,selection):
            raise MethodContextUnavailable()
        strategy=_strategy(cur,goal,variant)
        if strategy is None:
            raise MethodContextUnavailable()
        binding="GOAL_PRIVATE"
    else:
        if (run is None or run["task_id"] is None or run["task_goal_id"]!=gid
            or _selection(cur,goal) is not None
            or (variant is not None and variant["strategy_id"] is not None)):
            raise MethodContextUnavailable()
        selection=strategy=None
        binding="TASK_SHARED" if variant is None else "TASK_PRIVATE"
    record=None
    revision=variant["current_revision"] if variant else None
    if variant is not None:
        if not current(cur,uid,iid,"variant",variant["variant_id"],revision):
            raise MethodContextUnavailable()
        cur.execute(
            """SELECT * FROM personalized_procedure_revisions WHERE variant_id=%s
               AND revision=%s AND user_id=%s AND instance_id=%s""",
            (variant["variant_id"],revision,uid,iid))
        record=cur.fetchone()
        if record is None:
            raise MethodContextUnavailable()
        template_id=variant["template_id"]
        template_version=record["template_version"]
        persona_id=variant["persona_id"]
    else:
        template_id=run["template_id"]
        template_version=run["template_version"]
        persona_id=run["persona_id"]
    definition=_definition(cur,template_id,template_version,persona_id)
    if definition.components:
        raise MethodContextUnavailable()
    actual={}
    common_blockers=[]
    rows=()
    if run is not None:
        if (run["variant_revision"]!=revision or run["template_id"]!=template_id
            or run["template_version"]!=template_version
            or run["runtime_optional_step_id"] is not None
            or not current(cur,uid,iid,"run",run["run_id"])):
            raise MethodContextUnavailable()
        if run["status"] not in ("ACTIVE","USER_CONFIRMED"):
            common_blockers.append("RUN_NOT_READY")
        if run["task_id"] is not None:
            task=next((t for t in tasks if t.task_id==run["task_id"]),None)
            if task is None or task.goal_id!=gid:
                raise MethodContextUnavailable()
            if not task.actionable and not (task.effective_completion and run["status"]=="USER_CONFIRMED"):
                common_blockers.append("LINKED_TASK_NOT_READY")
        rows=_step_rows(cur,run,remaining)
    if record is not None:
        steps,_=_render_plan(cur,definition,persona_id,record["parameters"],
                            record["step_text_overrides"],record["adaptation_reason"])
    else:
        steps=_shared_steps(definition,rows)
    if not steps:
        raise MethodContextUnavailable()
    if len(steps)>remaining:
        raise MethodContextUnavailable("CONTEXT_BUDGET")
    digest=_method_digest(steps)
    required=variant is not None and _required(variant)
    review=_latest(cur,variant) if required else None
    review_id=review["review_id"] if review else None
    review_state=("NOT_REQUIRED" if not required
        else "CURRENT" if _current(cur,variant,goal,selection,review)
        else "REASSESSMENT_REQUIRED" if review else "UNREVIEWED")
    reviewed_report_id=review["reviewed_report_id"] if review else None
    completion_id=None
    task_review=(binding=="TASK_PRIVATE" and revision>=2
                 and any(step.executor=="AGENT" for step in steps))
    if task_review:
        review_state,head,completion_id=task_method_planning_state(cur,actor,iid,run["run_id"],gid)
        review_id=head["event_id"] if head else None
        reviewed_report_id=head["payload"].get("reviewed_report_id") if head else None
    if run is not None:
        if run["steps_sha256"]!=digest or len(rows)!=len(steps):
            raise MethodContextUnavailable()
        for index,(row,step) in enumerate(zip(rows,steps),1):
            if (row["position"]!=index or not row["evidence_current"]
                or (row["last_step_event_id"] is None and row["status"]!="NOT_STARTED")
                or any(row[k]!=getattr(step,k) for k in ("step_id","instruction","success_test","executor","capability"))):
                raise MethodContextUnavailable()
            actual[step.step_id]=row
    # Acceptance can precede explicit run FINISH. Only a fully resolved
    # exact completed method may lose its execution-readiness blocker.
    # An incomplete method, or one completed via a different run, cannot.
    if (completion_id is not None and task.effective_completion
        and task.completion_id==completion_id
        and all(row["status"] in ("USER_CONFIRMED","VERIFIED") for row in actual.values())
        and "LINKED_TASK_NOT_READY" in common_blockers):
        common_blockers.remove("LINKED_TASK_NOT_READY")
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
        meta=SemanticMethodStep(binding=binding,variant_id=variant["variant_id"] if variant else None,
            variant_revision=revision,template_id=template_id,template_version=template_version,
            goal_version=goal["version"],strategy_id=variant["strategy_id"] if linked else None,
            selection_id=selection["selection_id"] if selection else None,contribution_review_id=review_id,
            reviewed_report_id=reviewed_report_id,contribution_completion_id=completion_id,
            contribution_state=review_state,intended_contribution=variant["intended_contribution"] if linked else None,
            strategy_approach=strategy["approach"] if strategy else None,title=definition.title,purpose=definition.purpose,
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
    if variant is not None:
        after=read_variant(cur,actor,iid,variant["variant_id"])
        if task_review:
            fresh_state,latest,fresh_completion=task_method_planning_state(cur,actor,iid,run["run_id"],gid)
            latest_id=latest["event_id"] if latest else None
            if fresh_state!=review_state or fresh_completion!=completion_id:
                raise VersionConflict("Task method contribution context changed")
        else:
            latest=_latest(cur,after) if _required(after) else None
            latest_id=latest["review_id"] if latest else None
        if after["current_revision"]!=revision or latest_id!=review_id:
            raise VersionConflict("procedure method context changed")
    return tuple(items)


def linked_method_items(cur,actor,goal,*,remaining,tasks):
    rows=_run_rows(cur,goal,remaining)
    if not rows:
        raise VersionConflict("linked procedure work changed")
    items=[]
    for run in rows:
        variant=(read_variant(cur,actor,goal["instance_id"],run["variant_id"])
                 if run["variant_id"] is not None else None)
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
        if variant_id is not None and variant_id not in variants:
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
        pin=dict(run_id=str(run["run_id"]),run_version=run["version"],
            status=run["status"],steps_sha256=run["steps_sha256"],
            variant_revision=run["variant_revision"],
            task_id=str(run["task_id"]) if run["task_id"] else None,
            evidence_current=current(cur,uid,iid,"run",run["run_id"]),
            **(variants[variant_id] if variant_id is not None else {"variant_id":None}))
        # Preserve F8.7 variant-only digests. Task-bound runs additionally
        # pin both owner bindings, exact shared definition and step evidence
        # currentness (including corrected/blocked steps). 20 steps per run
        # is the existing materialized Procedure owner limit.
        if run["task_id"] is not None:
            try:
                steps=_step_rows(cur,run,20)
            except MethodContextUnavailable as exc:
                raise VersionConflict("Goal planning Procedure step budget exceeded") from exc
            pin.update(task_goal_id=str(run["task_goal_id"]) if run["task_goal_id"] else None,
                variant_goal_id=str(run["variant_goal_id"]) if run["variant_goal_id"] else None,
                template_id=str(run["template_id"]),template_version=run["template_version"],
                step_pins=[(s["step_id"],s["version"],s["status"],
                            str(s["last_step_event_id"]) if s["last_step_event_id"] else None,
                            s["evidence_current"]) for s in steps])
            if (variant_id is not None and run["variant_goal_id"] is None
                    and run["variant_revision"]>=2 and any(s["executor"]=="AGENT" for s in steps)):
                state,head,completion_id=task_method_planning_state(cur,actor,iid,run["run_id"],goal["goal_id"])
                pin.update(task_method_review_state=state,
                           task_method_review_id=str(head["event_id"]) if head else None)
                if completion_id is not None:
                    pin["task_method_completion_id"]=str(completion_id)
        pins.append(pin)
    try:
        fresh=_run_rows(cur,goal,min(remaining,MAX_ITEMS))
    except MethodContextUnavailable as exc:
        raise VersionConflict("Goal planning Procedure review budget exceeded") from exc
    if _pins(fresh)!=_pins(rows):
        raise VersionConflict("procedure run context changed")
    for run,pin in zip(fresh,pins):
        if "task_method_review_state" in pin:
            state,head,completion_id=task_method_planning_state(cur,actor,iid,run["run_id"],goal["goal_id"])
            if (state!=pin["task_method_review_state"]
                    or (str(head["event_id"]) if head else None)!=pin["task_method_review_id"]
                    or (str(completion_id) if completion_id else None)!=pin.get("task_method_completion_id")):
                raise VersionConflict("Task method contribution context changed")
    # Compare heads too, without acquiring the variant's earlier lock.
    for variant_id,before in variants.items():
        variant=read_variant(cur,actor,iid,variant_id)
        review=_latest(cur,variant) if _required(variant) else None
        if (variant["current_revision"]!=before["current_revision"]
            or (str(review["review_id"]) if review else None)!=before["review_id"]):
            raise VersionConflict("procedure method context changed")
    encoded=json.dumps(pins,sort_keys=True,separators=(",",":"))
    return hashlib.sha256(encoded.encode()).hexdigest(),len(rows)
