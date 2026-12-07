"""MVP-06B: ProcedureRun-owned, delivered guidance and bounded user reports.

A response binding records which pinned step/status was shown, not whether
the action succeeded. The existing owner contracts remain the only writers
of run/step progress. Conversation owns delivery and thread attention.
"""
from datetime import timedelta
from uuid import UUID

from .procedure_guidance_contracts import (
    parse_guidance,parse_contextual_guidance,CONFIRMATION,STEP_REPORTS,
)
from .procedure_run_contracts import (
    RecordProcedureStepCommand,AcknowledgeProcedureInstructionCommand,
    SetProcedureRunStatusCommand,ProcedureRunResult,DecideRuntimeBranchCommand,
    CorrectProcedureStepCommand,
)
from .adaptive_procedure_guidance import (
    BRANCH_ACTIONS,BRANCH_BINDINGS,DIAGNOSTIC_ACTIONS,
    branch_prompt,apply_branch_dialogue,validate_branch_approval,
    diagnostic_prompt,apply_diagnostic_dialogue,
)
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import current as evidence_current
from .task_state import _graph_read_lock,_graph_lock,_confirmation_state
from .procedure_navigation import (
    NAVIGATION_ACTIONS,focused_link,navigation_head,current_review,
    prepare_navigation,validate_navigation_delivery,accept_navigation,
)

_FINISHED={"USER_CONFIRMED","VERIFIED","SKIPPED"}
_TERMINAL={"USER_CONFIRMED","CANCELLED"}
_UNBOUND="I can't identify a current guided procedure. Use 'Continue procedure: <title or run ID>'."
_STALE="The tracked progress changed. Continue the named procedure to see its current step."


def _previous(cur,*,user_id,instance_id,conversation_id,turn_id,generation):
    """Exactly adjacent, acknowledged response; no guess from model text."""
    cur.execute(
        """SELECT g.*,p.input_text AS prior_input,p.created_at AS prior_at,
                  r.response_text,r.delivered_at AS prior_delivered_at,
                  t.input_text AS current_input,t.created_at AS current_at
           FROM conversation_turns t
           JOIN conversation_turns p ON p.conversation_id=t.conversation_id
             AND p.user_id=t.user_id AND p.instance_id=t.instance_id
             AND p.sequence=t.sequence-1
           JOIN procedure_guidance_responses g ON g.turn_id=p.turn_id
             AND g.conversation_id=p.conversation_id AND g.user_id=p.user_id AND g.instance_id=p.instance_id
           JOIN conversation_responses r ON r.response_id=g.response_id
             AND r.turn_id=g.turn_id AND r.conversation_id=g.conversation_id
             AND r.user_id=g.user_id AND r.instance_id=g.instance_id
           JOIN conversations c ON c.conversation_id=t.conversation_id
             AND c.user_id=t.user_id AND c.instance_id=t.instance_id
             AND c.last_input_turn_id=t.turn_id
           WHERE t.turn_id=%s AND t.user_id=%s AND t.instance_id=%s
             AND t.conversation_id=%s AND t.selection_generation=%s AND t.status='PENDING'
             AND r.selection_generation=t.selection_generation
             AND r.delivery_status='DELIVERED' AND g.bound_at IS NOT NULL
             AND response_lineage_current(r.response_id,r.user_id,r.instance_id)
             AND r.delivered_at<=t.created_at AND g.bound_at<=t.created_at
             AND NOT EXISTS (
                 SELECT 1 FROM conversation_assistant_followups f
                 WHERE f.user_id=t.user_id AND f.instance_id=t.instance_id
                   AND f.conversation_id=t.conversation_id
                   AND f.delivered_at>r.delivered_at AND f.delivered_at<=t.created_at
             )""",
        (turn_id,user_id,instance_id,conversation_id,generation),
    )
    return cur.fetchone()


def _focused_run(cur,*,user_id,instance_id,conversation_id):
    link=focused_link(cur,user_id,instance_id,conversation_id)
    return link["run_id"] if link else None


def should_route_guidance(cur,*,user_id,instance_id,conversation_id,turn_id,generation,text):
    action=parse_guidance(text) or parse_contextual_guidance(text)
    if action is not None and action.contextual:
        prior=_previous(cur,user_id=user_id,instance_id=instance_id,
            conversation_id=conversation_id,turn_id=turn_id,generation=generation)
        return prior is not None and (action.kind!="DIAGNOSIS_REPORT" or prior["kind"]=="DIAGNOSIS")
    if action is None:
        return False
    if action.title is not None or action.kind.startswith("CONFIRM_") or action.kind=="CONTINUE_REVIEW":
        return True
    if action.kind in BRANCH_ACTIONS or action.kind in DIAGNOSTIC_ACTIONS or action.kind=="CORRECTION":
        return True  # explicit procedure-specific requests; unbound requests abstain
    if action.kind in STEP_REPORTS or action.kind in ("PAUSE","RESUME","CANCEL"):
        # Bare pause/resume/cancel may refer to other conversational work;
        # require a delivered binding. Explicit procedure-specific claims
        # can receive a canonical abstention if unbound.
        if text.strip().casefold().rstrip(".!") in ("pause","resume","cancel"):
            return _previous(cur,user_id=user_id,instance_id=instance_id,
                conversation_id=conversation_id,turn_id=turn_id,generation=generation) is not None
        return True
    # Bare navigation can also belong to ordinary, untracked discussion.
    return _previous(cur,user_id=user_id,instance_id=instance_id,
        conversation_id=conversation_id,turn_id=turn_id,generation=generation) is not None or (
        _focused_run(cur,user_id=user_id,instance_id=instance_id,conversation_id=conversation_id)
        is not None
    )


def _named_run(cur,actor,instance_id,title):
    try:
        run_id=UUID(title)
    except ValueError:
        run_id=None
    cur.execute(
        """SELECT r.run_id FROM procedure_runs r
           JOIN procedure_template_versions v ON v.template_id=r.template_id
             AND v.version=r.template_version
           WHERE r.user_id=%s AND r.instance_id=%s
             AND r.status IN ('ACTIVE','PAUSED','NEEDS_REVIEW')
             AND ((%s::uuid IS NOT NULL AND r.run_id=%s)
                  OR (%s::uuid IS NULL AND lower(v.definition->>'title')=lower(%s)))
           ORDER BY r.run_id LIMIT 2""",
        (actor.user_id,instance_id,run_id,run_id,run_id,title),
    )
    rows=cur.fetchall()
    return rows[0]["run_id"] if len(rows)==1 else None


def _title(cur,run):
    cur.execute(
        """SELECT definition->>'title' AS title FROM procedure_template_versions
           WHERE template_id=%s AND version=%s""",
        (run["template_id"],run["template_version"]),
    )
    return cur.fetchone()["title"]


def _steps(cur,run):
    cur.execute("SELECT * FROM procedure_run_steps WHERE run_id=%s ORDER BY position",
                (run["run_id"],))
    rows=list(cur.fetchall())
    if run["runtime_optional_step_id"] is not None:
        from .procedure_runtime_branch import branch_state
        state=branch_state(cur,run)
        if state=="REASSESSMENT_REQUIRED":
            rows=[{**row,"status":"AWAITING_DECISION"}
                  if row["step_id"]==run["runtime_optional_step_id"] else row for row in rows]
    return rows


def _outstanding(steps):
    return next((s for s in steps if s["status"] not in _FINISHED),None)


def _report_text(step):
    return (f"Step {step['position']} is recorded as user-reported done, not independently verified. "
            f"Check: {step['success_test']}. "
            "If it passed, say 'I confirm this step passed its check.' "
            "For an older report or a new conversation, first say 'I completed this step.'")


def _status_challenge(title,action,run_id):
    verb={"PAUSE":"Pause","RESUME":"Resume","CANCEL":"Cancel"}[action]
    return (f"{verb} the tracked procedure '{title}' (run {run_id})? "
            f"Reply '{CONFIRMATION[action]}' to confirm. Step progress is unchanged.")


def _guide_text(step,*,review=False):
    heading="Review step" if review else "Step"
    return (f"{heading} {step['position']} ({step['status']}): {step['instruction']}\n"
            f"Check: {step['success_test']}."
            + ("" if review else "\nWhen done, say 'I completed this step.'"))


def _bind(cur,actor,context,response_id,run,kind,step=None):
    cur.execute(
        """INSERT INTO procedure_guidance_responses(
               response_id,user_id,instance_id,conversation_id,turn_id,run_id,
               run_version,step_id,step_version,kind
           ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (response_id,actor.user_id,context.instance_id,context.conversation_id,
         context.turn_id,run["run_id"],run["version"],
         step["step_id"] if step else None,step["version"] if step else None,kind),
    )


def _base_command(context,scoped,run,*,source_turn=None,source_quote=None,approval=None):
    return dict(instance_id=context.instance_id,expected_generation=context.selection_generation,
        idempotency_key=f"guidance:{context.turn_id}",conversation_id=context.conversation_id,
        evidence_turn_id=source_turn or context.turn_id,
        evidence_quote=source_quote or scoped["input_text"],approval_turn_id=approval,
        run_id=run["run_id"],expected_run_version=run["version"])


def _last_report(cur,step):
    cur.execute(
        """SELECT source_turn_id,source_conversation_id,source_quote,kind,step_version
           FROM procedure_run_step_events WHERE step_event_id=%s AND run_id=%s
             AND step_id=%s AND user_id=%s AND instance_id=%s""",
        (step["last_step_event_id"],step["run_id"],step["step_id"],
         step["user_id"],step["instance_id"]),
    )
    return cur.fetchone()


def _validate_guidance_approval(cur,actor,cmd,source):
    """Owner-bound alternative to the public digest approval.

    Reconstruct the action from the exact current delivered challenge, not
    an arbitrary model label or a caller-provided approval boolean.
    """
    from .procedure_run_state import _run,_step
    if cmd.approval_turn_id is None or cmd.approval_turn_id==cmd.evidence_turn_id:
        raise PermissionDenied("guided change requires a distinct approval turn")
    prior=_previous(cur,user_id=actor.user_id,instance_id=cmd.instance_id,
        conversation_id=cmd.conversation_id,turn_id=cmd.approval_turn_id,
        generation=cmd.expected_generation)
    action=parse_guidance(prior["current_input"]) if prior else None
    if (prior is None or action is None or prior["run_id"]!=cmd.run_id
            or prior["run_version"]!=cmd.expected_run_version
            or prior["current_at"]<=source["created_at"]
            or prior["current_at"]>source["created_at"]+timedelta(days=1)):
        raise PermissionDenied("guided approval does not match delivered challenge")
    run=_run(cur,actor,cmd.instance_id,cmd.run_id)
    if run["version"]!=cmd.expected_run_version:
        raise PermissionDenied("guided approval is stale")
    if isinstance(cmd,CorrectProcedureStepCommand):
        step=_step(cur,cmd.run_id,cmd.step_id)
        proposal=parse_guidance(prior["prior_input"])
        if (action.kind!="CONFIRM_CORRECTION" or prior["kind"]!="CORRECTION"
                or prior["step_id"]!=cmd.step_id or prior["step_version"]!=step["version"]
                or cmd.expected_step_version!=step["version"] or step["executor"]!="USER"
                or step["status"] not in ("USER_REPORTED_DONE","USER_CONFIRMED")
                or (step["status"]=="USER_CONFIRMED" and not _confirmed_review_current(cur,run,step,prior))
                or step["last_step_event_id"]!=cmd.superseded_step_event_id
                or proposal is None or proposal.kind!="CORRECTION" or proposal.detail!=cmd.reason
                or cmd.evidence_turn_id!=prior["turn_id"] or cmd.evidence_quote!=prior["prior_input"]
                or prior["response_text"]!=_correction_challenge(step,cmd.reason)):
            raise PermissionDenied("guided correction approval mismatch")
    elif isinstance(cmd,DecideRuntimeBranchCommand):
        validate_branch_approval(cur,run,cmd,prior,action)
    elif isinstance(cmd,SetProcedureRunStatusCommand):
        if (cmd.action not in CONFIRMATION or action.kind!="CONFIRM_"+cmd.action
                or prior["kind"]!=cmd.action or cmd.evidence_turn_id!=prior["turn_id"]
                or cmd.evidence_quote!=prior["prior_input"]
                or prior["response_text"]!=_status_challenge(_title(cur,run),cmd.action,run["run_id"])):
            raise PermissionDenied("guided status confirmation mismatch")
    elif isinstance(cmd,RecordProcedureStepCommand):
        step=_step(cur,cmd.run_id,cmd.step_id)
        report=_last_report(cur,step)
        if (cmd.outcome!="USER_CONFIRMED" or cmd.detail is not None
                or action.kind!="USER_CONFIRMED" or prior["kind"]!="REPORT"
                or prior["step_id"]!=cmd.step_id or prior["step_version"]!=cmd.expected_step_version
                or step["version"]!=cmd.expected_step_version or step["executor"]!="USER"
                or step["status"]!="USER_REPORTED_DONE" or report is None
                or report["kind"]!="USER_REPORTED_DONE" or report["step_version"]!=step["version"]
                or report["source_conversation_id"]!=cmd.conversation_id
                or report["source_turn_id"]!=cmd.evidence_turn_id
                or report["source_quote"]!=cmd.evidence_quote
                or prior["response_text"]!=_report_text(step)):
            raise PermissionDenied("guided step confirmation mismatch")
    else:
        raise PermissionDenied("unsupported conversational procedure approval")


def _renew_report_apply(cur,actor,cmd,receipt):
    """Refresh explicit completion evidence, not the outcome or definition.

    A report from another conversation or outside the approval window
    cannot be used as if it were authenticated in the current conversation.
    Re-reporting a completed user action supplies a new provenance event.
    """
    from .procedure_run_state import _step_admission,_evidence_step_event
    run,step=_step_admission(cur,actor,cmd)
    prior=_previous(cur,user_id=actor.user_id,instance_id=cmd.instance_id,
        conversation_id=cmd.conversation_id,turn_id=cmd.evidence_turn_id,
        generation=cmd.expected_generation)
    action=parse_guidance(prior["current_input"]) if prior else None
    if (prior is None or prior["kind"]!="REPORT" or prior["run_id"]!=cmd.run_id
            or prior["run_version"]!=run["version"] or prior["step_id"]!=cmd.step_id
            or prior["step_version"]!=step["version"] or action is None
            or action.kind!="USER_REPORTED_DONE" or cmd.outcome!="USER_REPORTED_DONE"
            or step["executor"]!="USER" or step["status"]!="USER_REPORTED_DONE"
            or prior["response_text"]!=_report_text(step)):
        raise PermissionDenied("renewed step report requires a delivered current report")
    return _evidence_step_event(cur,actor,cmd,run,step,receipt,
        kind="USER_REPORTED_DONE",after="USER_REPORTED_DONE")


def _owner_command(cur,actor,cmd,kind,apply,*,approval=False):
    from .procedure_state import _command_in_transaction
    return _command_in_transaction(cur,actor,cmd,"procedure.guidance."+kind+".v1",
        lambda cursor,receipt: apply(cursor,actor,cmd,receipt),
        result_type=ProcedureRunResult,requires_approval=approval,
        approval_validator=_validate_guidance_approval if approval else None)


def _correction_challenge(step,reason):
    return (f"Correct the completion report for step {step['position']}? Reason: {reason} "
            "Say 'Confirm correcting this step.' to mark it as needing review. "
            "No progress has changed yet.")


def _confirmed_review_current(cur,run,step,binding):
    """Exact delivered review head, not an arbitrary earlier step reference."""
    head=navigation_head(cur,run)
    if head is None:
        return False
    anchor=(binding["response_id"] if binding["kind"]=="REVIEW"
            else binding["navigation_anchor_response_id"])
    if anchor!=head["response_id"]:
        return False
    selected=current_review(cur,run,_steps(cur,run),head)
    return (selected is not None and selected["step_id"]==step["step_id"]
            and selected["version"]==step["version"])


def _correct_dialogue(cur,actor,context,scoped,response_id,run,prior,current,outstanding,action):
    from .procedure_run_state import _correct_step_apply,_run
    from .workflow_evidence import lock_scope,require_command_source
    if (run["status"] not in ("ACTIVE","NEEDS_REVIEW") or prior is None
            or prior["run_id"]!=run["run_id"] or prior["run_version"]!=run["version"] or current is None
            or prior["step_version"]!=current["version"]
            or current["executor"]!="USER" or current["status"] not in ("USER_REPORTED_DONE","USER_CONFIRMED")
            or current["last_step_event_id"] is None
            or scoped["turn_at"]>prior["prior_at"]+timedelta(days=1)):
        return "I need the current delivered completion report before correcting it. Continue the named procedure."
    confirmed=current["status"]=="USER_CONFIRMED"
    if not confirmed and (outstanding is None or current["step_id"]!=outstanding["step_id"]):
        return "Request the current completion report before proposing a correction."
    if action.kind=="CORRECTION":
        if prior["kind"]!=("REVIEW" if confirmed else "REPORT"):
            return "Request a delivered review of the confirmed step or the current completion report before proposing a correction."
        lock_scope(cur,actor.user_id,context.instance_id)
        if confirmed and not _confirmed_review_current(cur,run,current,prior):
            return _STALE
        cur.execute("SELECT response_lineage_current(%s,%s,%s) AS eligible",
                    (prior["response_id"],actor.user_id,context.instance_id))
        if not cur.fetchone()["eligible"]:
            return _STALE
        _bind(cur,actor,context,response_id,run,"CORRECTION",current)
        if confirmed:
            cur.execute(
                """UPDATE procedure_guidance_responses SET navigation_anchor_response_id=%s
                   WHERE response_id=%s AND user_id=%s AND instance_id=%s""",
                (prior["response_id"],response_id,actor.user_id,context.instance_id))
        return _correction_challenge(current,action.detail)
    proposal=parse_guidance(prior["prior_input"])
    if prior["kind"]!="CORRECTION" or proposal is None or proposal.kind!="CORRECTION":
        return _STALE
    cmd=CorrectProcedureStepCommand(**_base_command(context,scoped,run,
        source_turn=prior["turn_id"],source_quote=prior["prior_input"],approval=context.turn_id),
        step_id=current["step_id"],expected_step_version=current["version"],
        superseded_step_event_id=current["last_step_event_id"],reason=proposal.detail)
    try:
        with cur.connection.transaction():
            _owner_command(cur,actor,cmd,"correct",_correct_step_apply,approval=True)
            lock_scope(cur,actor.user_id,context.instance_id)
            require_command_source(cur,actor,cmd)
            # The owner correction already changed the run/step versions;
            # recheck the original review source without demanding old versions.
            if confirmed:
                from .procedure_navigation import _sources_current
                head=navigation_head(cur,run)
                if (head is None or head["response_id"]!=prior["navigation_anchor_response_id"]
                        or not _sources_current(cur,run,head)):
                    raise VersionConflict("correction review withdrawn")
            cur.execute("SELECT response_lineage_current(%s,%s,%s) AS eligible",
                        (prior["response_id"],actor.user_id,context.instance_id))
            if not cur.fetchone()["eligible"]:
                raise VersionConflict("correction challenge withdrawn")
    except (PermissionDenied,VersionConflict):
        return _STALE
    run=_run(cur,actor,context.instance_id,run["run_id"])
    _bind(cur,actor,context,response_id,run,"STATUS")
    return "Completion report corrected. The step needs review; earlier evidence remains in history. Say 'Next step.' to review the pinned instruction."


def apply_guidance(cur,actor,context,scoped,response_id,action):
    if not action.contextual:
        if action.kind not in NAVIGATION_ACTIONS:
            return _apply_guidance(cur,actor,context,scoped,response_id,action)
        # Capture the exact implicit referent before rendering. The same
        # run/link or prior response must survive the late evidence fence.
        prior=_previous(cur,user_id=actor.user_id,instance_id=context.instance_id,
            conversation_id=context.conversation_id,turn_id=context.turn_id,
            generation=context.selection_generation)
        link=None
        if action.title is None and prior is None and action.kind!="RESUME":
            link=focused_link(cur,actor.user_id,context.instance_id,context.conversation_id)
        reference=dict(prior=prior if action.title is None else None,link=link,anchor=None)
        try:
            with cur.connection.transaction():
                result=_apply_guidance(cur,actor,context,scoped,response_id,action,
                                       navigation_reference=reference)
                prepare_navigation(cur,actor,context,response_id,action.kind,reference)
                return result
        except VersionConflict:
            return _STALE
    def previous():
        return _previous(cur,user_id=actor.user_id,instance_id=context.instance_id,
            conversation_id=context.conversation_id,turn_id=context.turn_id,
            generation=context.selection_generation)
    prior=previous()
    allowed=("DIAGNOSIS",) if action.kind=="DIAGNOSIS_REPORT" else ("GUIDE","DIAGNOSIS")
    if (prior is None or prior["kind"] not in allowed
            or prior["step_id"] is None
            or prior["current_at"]>prior["prior_delivered_at"]+timedelta(days=1)):
        return "I'm not sure which step you mean. Continue the named procedure and report the current step."
    try:
        with cur.connection.transaction():
            text=_apply_guidance(cur,actor,context,scoped,response_id,action)
            # Owner locks and any report writes precede the Memory fence.
            # If the deictic referent was withdrawn, roll back the report,
            # receipt, event and newly generated binding together.
            from .workflow_evidence import lock_scope
            lock_scope(cur,actor.user_id,context.instance_id)
            current=previous()
            if current is None or current["response_id"]!=prior["response_id"]:
                raise VersionConflict("contextual procedure referent changed")
            return text
    except VersionConflict:
        return _STALE


def _apply_guidance(cur,actor,context,scoped,response_id,action,*,navigation_reference=None):
    """Conversation already fences the selected generation/latest turn.

    Lock the run before reading steps, and never hold this lock over a model
    call. A stale report/confirmation is refused; navigation can refresh.
    """
    from .procedure_run_state import (
        _run,_record_step_apply,_status_apply,_require_run_goal_not_achieved,ClosedRunGoal,
        _lock_run_dependencies,
    )
    prior=_previous(cur,user_id=actor.user_id,instance_id=context.instance_id,
        conversation_id=context.conversation_id,turn_id=context.turn_id,
        generation=context.selection_generation)
    if navigation_reference is not None and action.title is None:
        prior=navigation_reference["prior"]
        link=navigation_reference["link"]
        run_id=prior["run_id"] if prior else link["run_id"] if link else None
    else:
        run_id=(_named_run(cur,actor,context.instance_id,action.title) if action.title
                else prior["run_id"] if prior else None)
    if run_id is None:
        return _UNBOUND
    # Graph before run: match the existing Task/AGENT lock order.
    if action.kind in ("CONFIRM_CANCEL","CONFIRM_CORRECTION"):
        _graph_lock(cur,actor,context.instance_id)
    else:
        _graph_read_lock(cur,actor,context.instance_id)
    run=_run(cur,actor,context.instance_id,run_id)
    dependency_contexts=()
    if action.kind not in ("PAUSE","CANCEL","CONFIRM_PAUSE","CONFIRM_CANCEL","CONFIRM_RESUME"):
        dependency_contexts=_lock_run_dependencies(cur,actor,context.instance_id,run)
    if action.kind not in ("PAUSE","CANCEL","CONFIRM_PAUSE","CONFIRM_CANCEL"):
        if not evidence_current(cur,actor.user_id,context.instance_id,"run_base",run_id):
            return "The recorded procedure evidence requires reassessment. No step was changed."
        # Confirmed resumption must acquire the relationship fence and the
        # complete Goal lock union before any Goal lock. _status_apply
        # retains the closed-Goal check inside that transaction.
        if action.kind!="CONFIRM_RESUME":
            try:
                _require_run_goal_not_achieved(cur,actor,context.instance_id,run)
            except VersionConflict:
                return "The associated goal is closed. Reopen it explicitly before continuing work."
        if run["task_id"] is not None:
            unmet,_,_,_=_confirmation_state(cur,actor,context.instance_id,[run["task_id"]])
            if unmet.get(run["task_id"]):
                return "A task prerequisite requires reassessment. No step was changed."
    def blocked_instruction(*,prefix=""):
        # Evaluate only before issuing new guidance, after any factual
        # report/confirmation writes. Do not deny or roll back those reports.
        from .goal_dependency_readiness import dependency_blocker
        from .workflow_evidence import lock_scope
        if not any(dependency[1] for dependency in dependency_contexts):
            return None
        lock_scope(cur,actor.user_id,context.instance_id)
        for dependency in dependency_contexts:
            if dependency_blocker(cur,actor,dependency) is not None:
                _bind(cur,actor,context,response_id,run,"STATUS")
                return (prefix+"A goal prerequisite is unfinished or requires reassessment. "
                        "No further instruction was issued. Recorded progress is unchanged by this block.")
        return None

    title=_title(cur,run)
    steps=_steps(cur,run)
    outstanding=_outstanding(steps)
    current=next((s for s in steps if prior and prior["run_id"]==run_id
                  and s["step_id"]==prior["step_id"]),None)
    kind=action.kind
    # Navigation may reuse a current delivered review, never a stale
    # execution/approval binding. Named NEXT deliberately resumes execution.
    review=None
    if navigation_reference is not None and kind in ("BACK","REPEAT","CLARIFY","CONTINUE_REVIEW"):
        head=navigation_head(cur,run)
        review=current_review(cur,run,steps,head)
        if review is not None:
            navigation_reference["anchor"]=head["response_id"]
        # Adjacent review from before migration has no durable cursor;
        # do not invent one. Stale adjacent versions cannot select a step.
        if current is not None and (prior["run_version"]!=run["version"]
                                   or prior["step_version"]!=current["version"]):
            current=None

    if run["status"] in _TERMINAL:
        if run["status"]=="USER_CONFIRMED" and run["runtime_optional_step_id"] is not None:
            from .procedure_runtime_branch import branch_state
            if branch_state(cur,run)=="REASSESSMENT_REQUIRED":
                return ("The recorded finish is historical; the runtime branch decision requires "
                        "reassessment. No step was changed.")
        return f"The tracked procedure '{title}' is {run['status']}. No step was changed."
    if kind in BRANCH_ACTIONS:
        if run["status"]=="PAUSED":
            return "Resume the paused procedure before reviewing its optional step."
        return apply_branch_dialogue(cur,actor,context,scoped,response_id,run,prior,action,
                                     dependency_contexts)
    if kind in ("CORRECTION","CONFIRM_CORRECTION"):
        return _correct_dialogue(cur,actor,context,scoped,response_id,run,prior,current,outstanding,action)
    if kind.startswith("CONFIRM_"):
        requested=kind.removeprefix("CONFIRM_")
        eligible={"PAUSE":("ACTIVE","NEEDS_REVIEW"),"RESUME":("PAUSED",),
                  "CANCEL":("ACTIVE","PAUSED","NEEDS_REVIEW")}
        if (prior is None or prior["kind"]!=requested or prior["run_version"]!=run["version"]
                or run["status"] not in eligible.get(requested,())
                or scoped["turn_at"]>prior["prior_at"]+timedelta(days=1)):
            return _STALE
        cmd=SetProcedureRunStatusCommand(**_base_command(context,scoped,run,
            source_turn=prior["turn_id"],source_quote=prior["prior_input"],
            approval=context.turn_id),action=requested)
        if requested=="RESUME":
            from .goal_dependency_readiness import GoalDependencyBlocked
            # Roll back the attempted transition, receipt and event as a
            # unit, while retaining the surrounding conversational turn.
            try:
                with cur.connection.transaction():
                    result=_owner_command(cur,actor,cmd,"status",_status_apply,approval=True)
            except GoalDependencyBlocked:
                return "A goal prerequisite is unfinished or requires reassessment. The procedure remains paused."
            except ClosedRunGoal:
                return "The associated goal is closed. Reopen it explicitly before continuing work."
        else:
            result=_owner_command(cur,actor,cmd,"status",_status_apply,approval=True)
        run=_run(cur,actor,context.instance_id,run_id)
        steps=_steps(cur,run)
        outstanding=_outstanding(steps)
        if requested!="RESUME":
            _bind(cur,actor,context,response_id,run,"STATUS")
            return f"Procedure '{title}' is now {run['status'].lower()}. Step progress is unchanged."
        kind="NEXT"
    if kind in CONFIRMATION:
        eligible={"PAUSE":("ACTIVE","NEEDS_REVIEW"),"RESUME":("PAUSED",),
                  "CANCEL":("ACTIVE","PAUSED","NEEDS_REVIEW")}
        if kind=="RESUME" and run["status"] in ("ACTIVE","NEEDS_REVIEW"):
            kind="NEXT"
        elif run["status"] in eligible[kind]:
            _bind(cur,actor,context,response_id,run,kind)
            return _status_challenge(title,kind,run["run_id"])
        else:
            _bind(cur,actor,context,response_id,run,"STATUS")
            return f"Procedure '{title}' is {run['status'].lower()}. No status change is needed."
    if run["status"]=="PAUSED":
        _bind(cur,actor,context,response_id,run,"STATUS")
        return f"Procedure '{title}' is paused. Say 'Resume this procedure.' to request resumption."
    if kind=="CONTINUE_REVIEW" and review is None:
        return "There is no current delivered review position. Continue the named procedure to see its unresolved step."
    if kind in DIAGNOSTIC_ACTIONS:
        return apply_diagnostic_dialogue(cur,actor,context,scoped,response_id,
                                         run,prior,current,outstanding,action)
    if kind=="BACK" or kind=="CONTINUE_REVIEW" or (kind in ("REPEAT","CLARIFY") and review is not None):
        anchor=review or outstanding
        from .procedure_navigation import review_step_selected
        selected=[s for s in steps if review_step_selected(cur,run,s)]
        if not selected:
            return "There is no selected step available for review. No instruction was issued."
        target=anchor
        if kind=="BACK":
            target=next((s for s in reversed(selected)
                         if anchor is None or s["position"]<anchor["position"]),
                        anchor)
        if target is None:
            return "There is no earlier selected step. No instruction was issued."
        if not review_step_selected(cur,run,target):
            return "This optional step is not on the current executable path. No instruction was issued."
        from .procedure_navigation import _step_source_current
        if not _step_source_current(cur,run,target):
            return "The recorded step evidence requires reassessment. No step was changed."
        blocked=blocked_instruction()
        if blocked is not None:
            return blocked
        _bind(cur,actor,context,response_id,run,"REVIEW",target)
        boundary="There is no earlier selected step.\n" if kind=="BACK" and target==anchor else ""
        return boundary+_guide_text(target,review=True)+"\nReview only; recorded progress is unchanged."
    def branch_needs_renewal():
        from .procedure_runtime_branch import branch_state
        return (run["runtime_optional_step_id"] is not None
                and (outstanding is None or outstanding["step_id"]==run["runtime_optional_step_id"])
                and branch_state(cur,run)=="REASSESSMENT_REQUIRED")

    if branch_needs_renewal():
        if kind in STEP_REPORTS:
            return "The recorded optional-step decision requires fresh evidence and approval. No step was changed."
        return branch_prompt(cur,actor,context,response_id,run)
    if outstanding is None:
        _bind(cur,actor,context,response_id,run,"STATUS")
        if any(s["status"]=="SKIPPED" for s in steps):
            return "All selected steps are user-confirmed or verified. The optional step was skipped, not completed. The run is not finalized automatically."
        return "All recorded steps are user-confirmed or verified. The run is not finalized automatically."
    if kind in STEP_REPORTS:
        if outstanding["status"]=="AWAITING_DECISION":
            return "The optional step requires an explicitly approved runtime decision. No step was changed."
        if (prior is None or prior["run_version"]!=run["version"] or current is None
                or prior["step_version"]!=current["version"]
                or current["step_id"]!=outstanding["step_id"] or current["executor"]!="USER"):
            return _STALE
        if kind=="USER_CONFIRMED":
            report=_last_report(cur,current)
            if (prior["kind"]!="REPORT" or current["status"]!="USER_REPORTED_DONE"
                    or report is None or report["kind"]!="USER_REPORTED_DONE"
                    or report["source_conversation_id"]!=context.conversation_id
                    or report["step_version"]!=current["version"]):
                if current["status"]=="USER_REPORTED_DONE":
                    _bind(cur,actor,context,response_id,run,"REPORT",current)
                    return _report_text(current)
                return "I need a current user completion report and delivered check before confirmation."
            # The existing owner requires report and approval in the same
            # conversation. A fresh explicit re-report can renew the source.
            cur.execute("SELECT created_at FROM conversation_turns WHERE turn_id=%s",
                        (report["source_turn_id"],))
            if scoped["turn_at"]>cur.fetchone()["created_at"]+timedelta(days=1):
                _bind(cur,actor,context,response_id,run,"REPORT",current)
                return _report_text(current)
            cmd=RecordProcedureStepCommand(**_base_command(context,scoped,run,
                source_turn=report["source_turn_id"],source_quote=report["source_quote"],
                approval=context.turn_id),step_id=current["step_id"],
                expected_step_version=current["version"],outcome=kind)
            _owner_command(cur,actor,cmd,"confirm",_record_step_apply,approval=True)
            run=_run(cur,actor,context.instance_id,run_id)
            steps=_steps(cur,run)
            outstanding=_outstanding(steps)
            if branch_needs_renewal():
                return "Step user-confirmed. "+branch_prompt(cur,actor,context,response_id,run)
            if outstanding is None:
                _bind(cur,actor,context,response_id,run,"STATUS")
                return "Step user-confirmed. All recorded steps are now confirmed or verified; the run is not finalized automatically."
            kind="NEXT"
        else:
            if prior["kind"]=="REPORT" and current["status"]=="USER_REPORTED_DONE":
                if kind!="USER_REPORTED_DONE":
                    return "The prior completion report requires an explicit evidence correction before a different outcome."
                report=_last_report(cur,current)
                if report is None or report["kind"]!="USER_REPORTED_DONE":
                    return "The saved completion evidence needs review before it can be renewed."
                cur.execute("SELECT created_at FROM conversation_turns WHERE turn_id=%s",
                            (report["source_turn_id"],))
                report_at=cur.fetchone()["created_at"]
                if (report["source_conversation_id"]!=context.conversation_id
                        or scoped["turn_at"]>report_at+timedelta(days=1)):
                    cmd=RecordProcedureStepCommand(**_base_command(context,scoped,run),
                        step_id=current["step_id"],expected_step_version=current["version"],
                        outcome=kind)
                    _owner_command(cur,actor,cmd,"renew-report",_renew_report_apply)
                    run=_run(cur,actor,context.instance_id,run_id)
                    current=_outstanding(_steps(cur,run))
                _bind(cur,actor,context,response_id,run,"REPORT",current)
                return _report_text(current)
            if prior["kind"] not in ("GUIDE","DIAGNOSIS") or current["status"]=="NOT_STARTED":
                return "First request the current unresolved step; a review is not a completion report."
            if current["status"]=="USER_REPORTED_DONE":
                return "The prior completion report requires an explicit evidence correction before a different outcome."
            recorded=current["status"]!=kind or kind in ("FAILED","BLOCKED")
            if recorded:
                cmd=RecordProcedureStepCommand(**_base_command(context,scoped,run),
                    step_id=current["step_id"],expected_step_version=current["version"],
                    outcome=kind,detail=action.detail)
                _owner_command(cur,actor,cmd,"report",
                    lambda c,a,cmd,receipt:_record_step_apply(c,a,cmd,receipt,
                        context_reference_response_id=prior["response_id"] if action.contextual else None))
                run=_run(cur,actor,context.instance_id,run_id)
                outstanding=_outstanding(_steps(cur,run))
            if kind=="USER_REPORTED_DONE":
                _bind(cur,actor,context,response_id,run,"REPORT",outstanding)
                return _report_text(outstanding)
            prefix=("Obstacle recorded; the step remains unresolved.\n"
                    if kind in ("FAILED","BLOCKED") else
                    "Attempt recorded; the step remains unresolved.\n" if recorded else
                    "An attempt is already recorded; the step remains unresolved.\n")
            blocked=blocked_instruction(prefix=prefix)
            if blocked is not None:
                return blocked
            if kind in ("FAILED","BLOCKED"):
                _bind(cur,actor,context,response_id,run,"DIAGNOSIS",outstanding)
                return prefix+diagnostic_prompt()
            _bind(cur,actor,context,response_id,run,"GUIDE",outstanding)
            return prefix+_guide_text(outstanding)

    if outstanding["status"]=="AWAITING_DECISION":
        return branch_prompt(cur,actor,context,response_id,run)
    if kind=="SKIP" and (outstanding["executor"]=="AGENT"
            or outstanding["status"]=="USER_REPORTED_DONE"
            or outstanding["step_id"]==run["runtime_optional_step_id"]):
        return "Skipping cannot complete this step. Use the existing completion check, authorized execution, or explicit optional-step decision."
    if outstanding["status"]=="USER_REPORTED_DONE" and outstanding["executor"]=="USER":
        _bind(cur,actor,context,response_id,run,"REPORT",outstanding)
        return _report_text(outstanding)
    blocked=blocked_instruction(prefix="Step user-confirmed. " if action.kind=="USER_CONFIRMED" else "")
    if blocked is not None:
        return blocked
    if outstanding["executor"]=="AGENT":
        _bind(cur,actor,context,response_id,run,"STATUS",outstanding)
        return "The next unresolved step requires authorized agent execution. No operation was started."
    if outstanding["status"] in ("FAILED","BLOCKED") and kind in ("NEXT","CLARIFY"):
        _bind(cur,actor,context,response_id,run,"DIAGNOSIS",outstanding)
        return diagnostic_prompt()
    _bind(cur,actor,context,response_id,run,"GUIDE",outstanding)
    prefix="Required steps cannot be marked complete by skipping.\n" if kind=="SKIP" else ""
    if kind=="CLARIFY":
        prefix="Here is the pinned instruction and its success check.\n"
    return prefix+_guide_text(outstanding)


def lock_guidance_delivery(cur,actor,row):
    """Before response-lineage/Memory locks: graph, run, then Goal union.

    Non-guidance deliveries take no Task graph lock. All guide/review
    bindings are checked again even when a step was already instructed.
    """
    from .procedure_run_state import _run,_lock_run_dependencies
    cur.execute(
        """SELECT run_id,kind FROM procedure_guidance_responses
           WHERE response_id=%s AND user_id=%s AND instance_id=%s""",
        (row["response_id"],actor.user_id,row["instance_id"]),
    )
    binding=cur.fetchone()
    if binding is None:
        return ()
    _graph_read_lock(cur,actor,row["instance_id"])
    run=_run(cur,actor,row["instance_id"],binding["run_id"])
    if binding["kind"] in ("GUIDE","REVIEW"):
        return _lock_run_dependencies(cur,actor,row["instance_id"],run)
    return ()


def bind_delivered_guidance(cur,actor,row,dependency_contexts):
    """Acknowledge instruction only after actual delivery of exact step.

    Late delivery may still be recorded by Conversation, but cannot create
    a current binding or overwrite newer run progress.
    """
    from .procedure_run_state import _run,_step,_instruction_apply
    cur.execute(
        """SELECT g.*,t.input_text,c.last_input_turn_id,c.revision
           FROM procedure_guidance_responses g
           JOIN conversation_turns t ON t.turn_id=g.turn_id
             AND t.conversation_id=g.conversation_id AND t.user_id=g.user_id AND t.instance_id=g.instance_id
           JOIN conversations c ON c.conversation_id=g.conversation_id
             AND c.user_id=g.user_id AND c.instance_id=g.instance_id
           WHERE g.response_id=%s AND g.user_id=%s AND g.instance_id=%s""",
        (row["response_id"],actor.user_id,row["instance_id"]),
    )
    binding=cur.fetchone()
    if (binding is None or binding["bound_at"] is not None
            or binding["last_input_turn_id"]!=row["turn_id"]
            or binding["revision"]!=row["context_revision"]+2):
        return
    run=_run(cur,actor,row["instance_id"],binding["run_id"])
    if run["version"]!=binding["run_version"]:
        return
    if not validate_navigation_delivery(cur,run,binding):
        return
    if (binding["kind"] not in ("PAUSE","CANCEL","STATUS")
            and not evidence_current(cur,actor.user_id,row["instance_id"],"run_base",run["run_id"])):
        return
    if binding["kind"] in ("GUIDE","REVIEW"):
        from .goal_dependency_readiness import dependency_blocker
        from .workflow_evidence import lock_scope
        if any(dependency[1] for dependency in dependency_contexts):
            lock_scope(cur,actor.user_id,row["instance_id"])
            if any(dependency_blocker(cur,actor,dependency) is not None
                   for dependency in dependency_contexts):
                # Delivery is a historical fact. Leave this binding unbound
                # and the Procedure step/version untouched.
                return
    step=None
    if binding["step_id"] is not None:
        step=_step(cur,run["run_id"],binding["step_id"])
        if step["version"]!=binding["step_version"]:
            return
        from .procedure_runtime_branch import branch_state
        if binding["kind"]=="CORRECTION" and step["status"]=="USER_CONFIRMED":
            from .workflow_evidence import lock_scope
            lock_scope(cur,actor.user_id,row["instance_id"])
            if not _confirmed_review_current(cur,run,step,binding):
                return
        if binding["kind"]=="REVIEW":
            from .procedure_navigation import _step_source_current
            from .workflow_evidence import lock_scope
            lock_scope(cur,actor.user_id,row["instance_id"])
            if not _step_source_current(cur,run,step):
                return
        if binding["kind"] in BRANCH_BINDINGS:
            # Decision questions/challenges are NOT instructions for the
            # optional step. Bind pending choices only while their prefix
            # and exact run/step versions are current.
            from .procedure_runtime_branch import read_branch
            from .workflow_evidence import lock_scope
            lock_scope(cur,actor.user_id,row["instance_id"])
            branch=read_branch(cur,run)
            if (branch is None or branch.step_id!=step["step_id"]
                    or not branch.prefix_ready
                    or run["status"] not in ("ACTIVE","NEEDS_REVIEW")):
                return
        elif step["step_id"]==run["runtime_optional_step_id"]:
            from .workflow_evidence import lock_scope
            lock_scope(cur,actor.user_id,row["instance_id"])
            if branch_state(cur,run)!="INCLUDE":
                return
    if (binding["kind"]=="GUIDE" and step is not None
            and step["status"]=="NOT_STARTED" and step["executor"]=="USER"
            and run["status"] in ("ACTIVE","NEEDS_REVIEW")):
        if step["instruction"] not in row["response_text"]:
            return
        command=AcknowledgeProcedureInstructionCommand(
            instance_id=row["instance_id"],expected_generation=row["selection_generation"],
            idempotency_key=f"guidance-delivery:{row['response_id']}",
            conversation_id=row["conversation_id"],evidence_turn_id=row["turn_id"],
            evidence_quote=binding["input_text"],run_id=run["run_id"],
            expected_run_version=run["version"],step_id=step["step_id"],
            expected_step_version=step["version"],response_id=row["response_id"],
        )
        from .goal_dependency_readiness import GoalDependencyBlocked
        try:
            with cur.connection.transaction():
                result=_owner_command(cur,actor,command,"delivery",
                    lambda c,a,cmd,receipt: _instruction_apply(
                        c,a,cmd,receipt,dependency_contexts=dependency_contexts))
        except GoalDependencyBlocked:
            return
        binding["run_version"]=result.version
        binding["step_version"]=result.step_version
    accept_navigation(cur,binding)
    cur.execute(
        """UPDATE procedure_guidance_responses SET bound_at=clock_timestamp(),
                  run_version=%s,step_version=%s,navigation_revision=%s
           WHERE response_id=%s AND user_id=%s AND instance_id=%s AND bound_at IS NULL""",
        (binding["run_version"],binding["step_version"],binding["navigation_revision"],
         row["response_id"],actor.user_id,row["instance_id"]),
    )
