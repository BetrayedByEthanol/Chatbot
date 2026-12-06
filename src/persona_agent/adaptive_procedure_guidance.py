"""Bounded adaptive dialogue over the existing Procedure owner contracts.

No inference, new execution grants, method rewrite or second run state.
Only authenticated observations in delivered, current procedure context
can generate a reviewed branch choice or an attributable failure assessment.
"""
from uuid import NAMESPACE_URL,uuid5

from .procedure_guidance_contracts import parse_guidance
from .procedure_run_contracts import DecideRuntimeBranchCommand
from .runtime import PermissionDenied,VersionConflict

BRANCH_ACTIONS=frozenset({"BRANCH_REVIEW","BRANCH_INCLUDE","BRANCH_SKIP",
                          "CONFIRM_BRANCH_INCLUDE","CONFIRM_BRANCH_SKIP"})
BRANCH_BINDINGS=frozenset({"BRANCH_QUESTION","BRANCH_INCLUDE","BRANCH_SKIP"})
DIAGNOSTIC_ACTIONS=frozenset({"DIAGNOSE","DIAGNOSIS_REPORT"})
_CONFIRM={"INCLUDE":"Confirm including the optional step.",
          "SKIP":"Confirm skipping the optional step."}


def _current_binding(prior,run,step,kinds):
    return (prior is not None and prior["kind"] in kinds
            and prior["run_id"]==run["run_id"] and prior["run_version"]==run["version"]
            and prior["step_id"]==step["step_id"] and prior["step_version"]==step["version"])


def _branch_choice_allowed(branch,choice):
    return branch.prefix_ready and (
        (branch.state=="REASSESSMENT_REQUIRED" and branch.recorded_decision==choice)
        or (branch.choice_change_allowed and branch.state!=choice))


def _branch_challenge(run,step,branch,choice,reason):
    verb="Include" if choice=="INCLUDE" else "Skip"
    return (f"{verb} optional step {step['position']} for this run? "
            f"Reported reason: {reason} "
            f"Reply '{_CONFIRM[choice]}' to confirm. "
            "No progress or method has changed.")


def branch_prompt(cur,actor,context,response_id,run):
    from .procedure_guidance import _bind
    from .procedure_run_state import _step
    from .procedure_runtime_branch import read_branch
    branch=read_branch(cur,run)
    if branch is None:
        return "This procedure has no declared runtime optional step."
    if not branch.prefix_ready:
        return "Confirm the preceding steps before reviewing the optional step."
    if not branch.choice_change_allowed and branch.state!="REASSESSMENT_REQUIRED":
        return "The optional step's path is already exposed or recorded. It cannot be removed or changed."
    step=_step(cur,run["run_id"],branch.step_id,lock=False)
    _bind(cur,actor,context,response_id,run,"BRANCH_QUESTION",step)
    if branch.state=="REASSESSMENT_REQUIRED" and not branch.choice_change_allowed:
        return (branch.question+" The recorded choice needs fresh evidence. "
                f"Restate the observation using '{branch.recorded_decision.title()} the optional step because ...'. "
                "The exposed step cannot be removed.")
    return ("The next optional step requires a reviewed runtime decision. "
            +branch.question+" Record an explicit include or skip decision before continuing. "
            "Say 'Include the optional step because ...' or 'Skip the optional step because ...'. "
            "No step was marked complete.")


def validate_branch_approval(cur,run,cmd,prior,action):
    """Reconstruct exact delivered choice from the authenticated proposal turn."""
    from .procedure_run_state import _step
    from .procedure_runtime_branch import read_branch
    proposal=parse_guidance(prior["prior_input"])
    step=_step(cur,run["run_id"],cmd.step_id)
    branch=read_branch(cur,run)
    expected="BRANCH_"+cmd.decision
    if (proposal is None or proposal.kind!=expected or proposal.detail!=cmd.reason
            or action.kind!="CONFIRM_"+expected
            or not _current_binding(prior,run,step,{expected})
            or cmd.expected_step_version!=step["version"]
            or branch is None or branch.step_id!=cmd.step_id
            or branch.revision!=cmd.expected_revision
            or not _branch_choice_allowed(branch,cmd.decision)
            or cmd.evidence_turn_id!=prior["turn_id"] or cmd.evidence_quote!=prior["prior_input"]
            or prior["response_text"]!=_branch_challenge(run,step,branch,cmd.decision,cmd.reason)):
        raise PermissionDenied("guided runtime branch approval does not match delivered challenge")


def _require_prior_response_current(cur,actor,context,prior):
    # Owner apply holds the late Memory fence. Recheck the delivered binding
    # here, not just before the owner transaction's final admission boundary.
    cur.execute("SELECT response_lineage_current(%s,%s,%s) AS current",
                (prior["response_id"],actor.user_id,context.instance_id))
    if not cur.fetchone()["current"]:
        raise VersionConflict("delivered procedure review evidence requires reassessment")


def apply_branch_dialogue(cur,actor,context,scoped,response_id,run,prior,action,contexts):
    from .procedure_guidance import _bind,_base_command,_owner_command,_STALE
    from .procedure_runtime_branch import read_branch,_decide_branch_apply
    from .procedure_run_state import _run,_step
    branch=read_branch(cur,run)
    if branch is None:
        return "This procedure has no declared runtime optional step."
    if action.kind=="BRANCH_REVIEW":
        return branch_prompt(cur,actor,context,response_id,run)
    step=_step(cur,run["run_id"],branch.step_id)
    if action.kind in ("BRANCH_INCLUDE","BRANCH_SKIP"):
        choice=action.kind.removeprefix("BRANCH_")
        if not _current_binding(prior,run,step,BRANCH_BINDINGS):
            return "Request a fresh optional-step review before choosing its path. No step was changed."
        if not _branch_choice_allowed(branch,choice):
            return "That choice is not available on the current path. Confirm preceding steps or review the recorded decision."
        _bind(cur,actor,context,response_id,run,action.kind,step)
        return _branch_challenge(run,step,branch,choice,action.detail)

    choice=action.kind.removeprefix("CONFIRM_BRANCH_")
    if not _current_binding(prior,run,step,{"BRANCH_"+choice}):
        return _STALE
    proposal=parse_guidance(prior["prior_input"])
    if proposal is None or proposal.kind!="BRANCH_"+choice or not _branch_choice_allowed(branch,choice):
        return _STALE
    cmd=DecideRuntimeBranchCommand(**_base_command(context,scoped,run,
        source_turn=prior["turn_id"],source_quote=prior["prior_input"],approval=context.turn_id),
        step_id=step["step_id"],expected_step_version=step["version"],
        expected_revision=branch.revision,decision=choice,reason=proposal.detail)
    try:
        with cur.connection.transaction():
            _owner_command(cur,actor,cmd,"branch",
                lambda c,a,cmd,receipt:_decide_branch_apply(c,a,cmd,receipt,dependency_contexts=contexts),
                approval=True)
            _require_prior_response_current(cur,actor,context,prior)
    except (PermissionDenied,VersionConflict):
        return "The optional-step approval is no longer current. Review the procedure again; no choice was changed."
    run=_run(cur,actor,context.instance_id,run["run_id"])
    _bind(cur,actor,context,response_id,run,"STATUS")
    if choice=="SKIP":
        return "Optional step skipped by your approval, not completed. The selected path is ready for final review; no run or task was finalized."
    return "Optional step included by your approval. Say 'Next step.' to continue with its pinned instruction."


def diagnostic_prompt():
    return ("What caused the obstacle: incorrect input, the environment, an unfinished action, "
            "the method itself, or its success check? "
            "For example, say 'The failure was caused by the environment: ...'. "
            "If unsure, describe an unknown cause. Say 'Repeat this step.' to review the pinned instruction.")


_REVIEW_TEXT={
    "CHECK_INPUTS":"Check the inputs against the pinned method before retrying. Which input differed from what was expected?",
    "CHECK_ENVIRONMENT":"Check the environment and prerequisites before changing the method. What differs from the expected setup?",
    "COMPLETE_REQUIRED_ACTION":"Identify the unfinished required action and resolve its obstacle before advancing.",
    "REVIEW_SUCCESS_CRITERIA":"Review whether the published success check measures the intended result; do not mark it passed yet.",
    "DIAGNOSE_STABLE_METHOD":"The stable method stays unchanged. Check whether its applicability and prerequisites fit this situation before considering another method.",
    "CLARIFY_CAUSE":"The cause remains uncertain. What did you observe at the point where the step stopped working?",
    "CONSIDER_PARAMETER_CHANGE":"Review a possible change to the approved personal parameters for a future run. No value has been selected.",
    "CONSIDER_PRIVATE_VARIANT":"Review a possible private adaptation for a future run; keep this run's pinned steps unchanged.",
    "CONSIDER_ALTERNATIVE_METHOD":"Review an alternative method against the original objective and reported obstacle.",
    "REASSESS_STALE_EVIDENCE":"The personal method has a newer revision. Review current evidence before recommending a change.",
}


def apply_diagnostic_dialogue(cur,actor,context,scoped,response_id,run,prior,current,outstanding,action):
    from .procedure_guidance import _bind,_base_command,_STALE
    from .procedure_state import _command_in_transaction,_definition
    from .procedure_learning_contracts import EvaluateProcedureRunCommand,ProcedureLearningResult
    from .procedure_learning_state import _evaluate_apply,_latest_evaluation,adaptation_review_action
    from .workflow_evidence import current as evidence_current
    if (outstanding is None or outstanding["executor"]!="USER"
            or outstanding["status"] not in ("FAILED","BLOCKED")
            or outstanding["last_step_event_id"] is None):
        return "There is no current reported user-step obstacle to diagnose. No progress was changed."
    if action.kind=="DIAGNOSE":
        _bind(cur,actor,context,response_id,run,"DIAGNOSIS",outstanding)
        return diagnostic_prompt()
    if not _current_binding(prior,run,outstanding,{"DIAGNOSIS"}):
        return _STALE
    if not evidence_current(cur,actor.user_id,context.instance_id,"step_event",outstanding["last_step_event_id"]):
        return "The obstacle report requires fresh evidence before diagnosis."
    latest=_latest_evaluation(cur,actor,context.instance_id,run["run_id"])
    # The user explicitly reports a failure cause, not a model-classified
    # causal finding. A conservative fixed confidence denotes unverified
    # testimony; no success or criterion claims are inferred.
    fields=_base_command(context,scoped,run)
    cmd=EvaluateProcedureRunCommand(**fields,
        evaluation_id=uuid5(NAMESPACE_URL,f"procedure-diagnosis:{context.turn_id}"),
        expected_previous_evaluation_id=latest["evaluation_id"] if latest else None,
        outcome="USER_REPORTED_FAILURE",failure_cause=action.cause,
        rationale=action.detail,supporting_step_event_ids=(outstanding["last_step_event_id"],),
        confidence=0.5)
    definition=_definition(cur,run["template_id"],run["template_version"],run["persona_id"])
    names=tuple(p.name for p in definition.parameters)
    next_action=adaptation_review_action(cmd.outcome,cmd.failure_cause,
                                        definition.policy,run["variant_id"],names)
    if run["variant_id"] is not None:
        cur.execute(
            """SELECT current_revision FROM personalized_procedures
               WHERE variant_id=%s AND user_id=%s AND instance_id=%s""",
            (run["variant_id"],actor.user_id,context.instance_id))
        variant=cur.fetchone()
        if variant is None or variant["current_revision"]!=run["variant_revision"]:
            next_action="REASSESS_STALE_EVIDENCE"
    try:
        with cur.connection.transaction():
            _command_in_transaction(cur,actor,cmd,"procedure.guidance.diagnosis.v1",
                lambda c,receipt:_evaluate_apply(c,actor,cmd,receipt,
                    context_reference_response_id=prior["response_id"] if action.contextual else None),
                result_type=ProcedureLearningResult,requires_approval=False)
            _require_prior_response_current(cur,actor,context,prior)
    except (PermissionDenied,VersionConflict):
        return "The diagnostic evidence is no longer current. Review the obstacle again before recording a cause."
    _bind(cur,actor,context,response_id,run,"DIAGNOSIS",outstanding)
    prefix=("Recorded your observation; the cause remains unclassified. " if action.contextual
            else "Recorded your reported cause, not a verified diagnosis. ")
    return (prefix+_REVIEW_TEXT[next_action]+" The step and method are unchanged.")
