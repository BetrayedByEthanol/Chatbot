"""Procedure-owned delivered navigation history; no execution mutation.

Use the existing response association as both immutable accepted action
history and indexed head. A response delivery is the idempotency/event
boundary, not a second run, operation or approval stream.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field
from psycopg.rows import dict_row

from .runtime import VersionConflict
from .workflow_evidence import current,lock_scope

NAVIGATION_ACTIONS=frozenset({"NEXT","BACK","REPEAT","CLARIFY","SKIP","CONTINUE_REVIEW","RESUME"})


def focused_link(cur,uid,iid,conversation_id):
    cur.execute(
        """SELECT r.run_id,l.event_id FROM conversations c
           JOIN procedure_run_thread_links l ON l.conversation_id=c.conversation_id
             AND l.thread_id=c.focus_thread_id AND l.user_id=c.user_id AND l.instance_id=c.instance_id
           JOIN procedure_runs r ON r.run_id=l.run_id AND r.user_id=l.user_id AND r.instance_id=l.instance_id
           WHERE c.conversation_id=%s AND c.user_id=%s AND c.instance_id=%s
             AND r.status IN ('ACTIVE','PAUSED','NEEDS_REVIEW')
             AND dialogue_turn_current(l.user_id,l.instance_id,l.conversation_id,l.source_turn_id)
           ORDER BY r.run_id LIMIT 2""",(conversation_id,uid,iid))
    rows=cur.fetchall()
    return rows[0] if len(rows)==1 else None


def navigation_head(cur,run):
    cur.execute(
        """SELECT * FROM procedure_guidance_responses
           WHERE user_id=%s AND instance_id=%s AND run_id=%s AND navigation_revision IS NOT NULL
           ORDER BY navigation_revision DESC LIMIT 1""",
        (run["user_id"],run["instance_id"],run["run_id"]))
    return cur.fetchone()


def _response_current(cur,run,response_id):
    if response_id is None:
        return True
    cur.execute(
        """SELECT response_lineage_current(r.response_id,r.user_id,r.instance_id) AS eligible
           FROM procedure_guidance_responses g JOIN conversation_responses r
             ON r.response_id=g.response_id AND r.user_id=g.user_id AND r.instance_id=g.instance_id
           WHERE g.response_id=%s AND g.user_id=%s AND g.instance_id=%s
             AND g.run_id=%s AND g.bound_at IS NOT NULL AND r.delivery_status='DELIVERED'""",
        (response_id,run["user_id"],run["instance_id"],run["run_id"]))
    row=cur.fetchone()
    return bool(row and row["eligible"])


def _link_source_current(cur,run,event_id):
    if event_id is None:
        return True
    cur.execute(
        """SELECT dialogue_turn_current(user_id,instance_id,conversation_id,source_turn_id) AS eligible
           FROM procedure_run_thread_links WHERE event_id=%s AND user_id=%s AND instance_id=%s AND run_id=%s""",
        (event_id,run["user_id"],run["instance_id"],run["run_id"]))
    row=cur.fetchone()
    return bool(row and row["eligible"])


def _sources_current(cur,run,binding):
    return (_response_current(cur,run,binding["response_id"])
        and _response_current(cur,run,binding["navigation_reference_response_id"])
        and _response_current(cur,run,binding["navigation_anchor_response_id"])
        and _link_source_current(cur,run,binding["navigation_link_event_id"]))


def current_review(cur,run,steps,head):
    if (head is None or head["kind"]!="REVIEW" or head["run_version"]!=run["version"]
        or run["status"] not in ("ACTIVE","NEEDS_REVIEW")
        or not _sources_current(cur,run,head)):
        return None
    step=next((s for s in steps if s["step_id"]==head["step_id"]
               and s["version"]==head["step_version"]
               and s["status"] not in ("SKIPPED","AWAITING_DECISION")),None)
    if step is not None and (not _step_source_current(cur,run,step)
                             or not review_step_selected(cur,run,step)):
        return None
    return step


def review_step_selected(cur,run,step):
    if step["status"] in ("SKIPPED","AWAITING_DECISION"):
        return False
    if step["step_id"]==run["runtime_optional_step_id"]:
        from .procedure_runtime_branch import branch_state
        return branch_state(cur,run)=="INCLUDE"
    return True


def _step_source_current(cur,run,step):
    if step["status"] in ("NOT_STARTED","NEEDS_REVIEW","AWAITING_DECISION","SKIPPED"):
        return True
    return (step["last_step_event_id"] is not None
            and current(cur,run["user_id"],run["instance_id"],"step_event",step["last_step_event_id"]))


def _reference_current(cur,run,binding):
    if not _response_current(cur,run,binding["navigation_reference_response_id"]):
        return False
    event=binding["navigation_link_event_id"]
    if event is not None:
        link=focused_link(cur,run["user_id"],run["instance_id"],binding["conversation_id"])
        if link is None or link["run_id"]!=run["run_id"] or link["event_id"]!=event:
            return False
    anchor=binding["navigation_anchor_response_id"]
    if anchor is not None:
        head=navigation_head(cur,run)
        if head is None or head["response_id"]!=anchor or not _sources_current(cur,run,head):
            return False
    return True


def prepare_navigation(cur,actor,context,response_id,action,reference):
    # The guidance owner already holds the run lock and applicable graph
    # and Goal locks. No additional domain lock after Memory.
    cur.execute("SELECT * FROM procedure_guidance_responses WHERE response_id=%s",(response_id,))
    binding=cur.fetchone()
    if binding is None or binding["kind"]=="RESUME":
        # Requesting resume from PAUSED only proposes a status change.
        # It is not accepted navigation until an instruction is delivered.
        return
    cur.execute("SELECT * FROM procedure_runs WHERE run_id=%s AND user_id=%s AND instance_id=%s",
                (binding["run_id"],actor.user_id,context.instance_id))
    run=cur.fetchone()
    prior,link=reference["prior"],reference["link"]
    binding.update(navigation_reference_response_id=prior["response_id"] if prior else None,
                   navigation_link_event_id=link["event_id"] if link else None,
                   navigation_anchor_response_id=reference["anchor"])
    lock_scope(cur,actor.user_id,context.instance_id)
    if not _reference_current(cur,run,binding):
        raise VersionConflict("procedure navigation referent changed")
    head=navigation_head(cur,run)
    expected=head["navigation_revision"] if head else 0
    cur.execute(
        """UPDATE procedure_guidance_responses SET navigation_action=%s,
                  navigation_expected_revision=%s,navigation_reference_response_id=%s,
                  navigation_link_event_id=%s,navigation_anchor_response_id=%s
           WHERE response_id=%s AND user_id=%s AND instance_id=%s""",
        (action,expected,binding["navigation_reference_response_id"],binding["navigation_link_event_id"],
         binding["navigation_anchor_response_id"],response_id,actor.user_id,context.instance_id))


def validate_navigation_delivery(cur,run,binding):
    if binding["navigation_action"] is None:
        return True
    # Conversation has already acquired its current response-lineage
    # fence, following the run/dependency lock. Recheck exact referents.
    lock_scope(cur,run["user_id"],run["instance_id"])
    head=navigation_head(cur,run)
    revision=head["navigation_revision"] if head else 0
    return (revision==binding["navigation_expected_revision"]
            and _reference_current(cur,run,binding))


def accept_navigation(cur,binding):
    if binding["navigation_action"] is not None:
        binding["navigation_revision"]=binding["navigation_expected_revision"]+1


class ProcedureNavigationView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    run_id:UUID
    run_version:int
    revision:int=Field(ge=0)
    mode:Literal["EXECUTION","REVIEW"]="EXECUTION"
    review_step_id:str|None=None
    execution_step_id:str|None=None
    last_action:str|None=None
    last_response_id:UUID|None=None
    next_interaction:Literal["AWAITING_USER_ACTION","AWAITING_CONFIRMATION","DIAGNOSTIC_REVIEW",
        "BRANCH_DECISION","AGENT_AUTHORIZATION_REQUIRED","PAUSED","NEEDS_REVIEW",
        "SOURCE_REASSESSMENT","NO_REMAINING_STEP","CANCELLED","FINISHED"]
    dispatch_authorized:Literal[False]=False


def read_procedure_navigation(connection,actor,instance_id,run_id):
    """Read the run and separately versioned navigation projection.

    No grant or independent verification is inferred from this hint.
    Keep the existing ProcedureRunView equality/next_step_id contract.
    """
    from .conversation import _require_actor
    from .goal_state import _read_selected
    from .operation_contracts import require_idle
    from .procedure_run_state import _run
    from .procedure_guidance import _steps,_outstanding
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        run=_run(cur,actor,instance_id,run_id,lock=False)
        lock_scope(cur,actor.user_id,instance_id)
        steps=_steps(cur,run)
        head=navigation_head(cur,run)
        base=current(cur,actor.user_id,instance_id,"run_base",run_id)
        stale_step=any(not _step_source_current(cur,run,s) for s in steps)
        review=current_review(cur,run,steps,head) if base and not stale_step else None
        step=_outstanding(steps)
        from .procedure_runtime_branch import branch_state
        branch_stale=(run["runtime_optional_step_id"] is not None
                      and branch_state(cur,run)=="REASSESSMENT_REQUIRED")
        needs_branch=branch_stale and (step is None or step["step_id"]==run["runtime_optional_step_id"])
        if run["status"]=="CANCELLED":
            next_interaction="CANCELLED"
        elif not base or stale_step:
            next_interaction="SOURCE_REASSESSMENT"
        elif run["status"]=="USER_CONFIRMED":
            next_interaction=("FINISHED" if current(cur,actor.user_id,instance_id,"run",run_id)
                              else "SOURCE_REASSESSMENT")
        elif run["status"]=="PAUSED":
            next_interaction="PAUSED"
        elif needs_branch:
            next_interaction="BRANCH_DECISION"
        elif step is None:
            next_interaction="NO_REMAINING_STEP"
        elif step["status"]=="AWAITING_DECISION":
            next_interaction="BRANCH_DECISION"
        elif run["status"]=="NEEDS_REVIEW":
            next_interaction="NEEDS_REVIEW"
        elif step["executor"]=="AGENT":
            next_interaction="AGENT_AUTHORIZATION_REQUIRED"
        elif step["status"]=="USER_REPORTED_DONE":
            next_interaction="AWAITING_CONFIRMATION"
        elif step["status"] in ("FAILED","BLOCKED"):
            next_interaction="DIAGNOSTIC_REVIEW"
        else:
            next_interaction="AWAITING_USER_ACTION"
        return ProcedureNavigationView(run_id=run_id,run_version=run["version"],
            revision=head["navigation_revision"] if head else 0,
            mode="REVIEW" if review else "EXECUTION",
            review_step_id=review["step_id"] if review else None,
            execution_step_id=(run["runtime_optional_step_id"] if next_interaction=="BRANCH_DECISION"
                else step["step_id"] if step and next_interaction not in
                ("CANCELLED","FINISHED","PAUSED","SOURCE_REASSESSMENT") else None),
            last_action=head["navigation_action"] if head else None,
            last_response_id=head["response_id"] if head else None,
            next_interaction=next_interaction)
