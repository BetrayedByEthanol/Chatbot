"""Read existing immutable Task/Procedure evidence through the Memory owner.

Status and receipts remain historical facts. Eligibility is not an implicit
correction, execution grant, or change to a fixed/shared method.
"""
from .runtime import VersionConflict

_FUNCTIONS={
    "task_plan":"workflow_task_plan_current",
    "task_report":"workflow_task_report_current",
    "task_confirmation":"workflow_task_confirmation_current",
    "step_event":"workflow_step_event_current",
    "evaluation":"workflow_evaluation_current",
    "proposal":"workflow_proposal_current",
    "variant":"workflow_variant_current",
    "run":"workflow_run_current",
    "run_base":"workflow_run_base_current",
    "agent_grant":"workflow_agent_grant_current",
}


def current(cur,user_id,instance_id,kind,*ids):
    function=_FUNCTIONS[kind]
    placeholders=",".join(["%s"]*(2+len(ids)))
    cur.execute(f"SELECT {function}({placeholders}) AS eligible",
                (user_id,instance_id,*ids))
    return bool(cur.fetchone()["eligible"])


def lock_scope(cur,user_id,instance_id):
    """Late shared fence against deferred Memory-owner commit triggers.

    Caller already owns domain/graph/operation locks. No owner writes that
    require Memory locks or model/tool calls may follow this lock.
    """
    cur.execute(
        """SELECT revision FROM historical_recall_revisions
           WHERE user_id=%s AND instance_id=%s FOR SHARE""",
        (user_id,instance_id),
    )
    if cur.fetchone() is None:
        raise VersionConflict("workflow evidence scope unavailable")


def require_current(cur,user_id,instance_id,kind,*ids):
    if not current(cur,user_id,instance_id,kind,*ids):
        raise VersionConflict(f"{kind} source evidence requires reassessment")


def require_command_source(cur,actor,command):
    cur.execute(
        "SELECT workflow_source_current(%s,%s,%s,%s,%s) AS eligible",
        (actor.user_id,command.instance_id,command.conversation_id,
         command.evidence_turn_id,command.approval_turn_id),
    )
    if not cur.fetchone()["eligible"]:
        raise VersionConflict("workflow command source evidence requires reassessment")


def source_current(cur,user_id,instance_id,conversation_id,turn_id,approval_turn_id=None):
    """Exact source eligibility; no inferred authority or history mutation."""
    cur.execute("SELECT workflow_source_current(%s,%s,%s,%s,%s) AS eligible",
                (user_id,instance_id,conversation_id,turn_id,approval_turn_id))
    return bool(cur.fetchone()["eligible"])


def require_source_current(cur,user_id,instance_id,conversation_id,turn_id,
                           approval_turn_id=None):
    if not source_current(cur,user_id,instance_id,conversation_id,turn_id,approval_turn_id):
        raise VersionConflict("source evidence requires reassessment")


def retained_review_current(cur,user_id,instance_id,review_id,surface):
    """Additional monotonic withdrawal/marker gate; not proof of approval."""
    cur.execute("SELECT NOT workflow_retention_dependency(%s,%s,%s,NULL,%s) AS eligible",
                (user_id,instance_id,review_id,surface))
    return bool(cur.fetchone()["eligible"])


def require_shared_run_evidence(cur,user_id,instance_id,run_id):
    """Late cross-scope publisher fence. Never wait on another scope."""
    cur.execute("SELECT lock_shared_run_evidence(%s,%s,%s) AS eligible",
                (user_id,instance_id,run_id))
    if not cur.fetchone()["eligible"]:
        raise VersionConflict("shared procedure publication evidence requires reassessment")
