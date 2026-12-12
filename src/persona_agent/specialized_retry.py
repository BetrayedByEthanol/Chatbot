"""Authenticated, exact source-pinned Procedure retry. No provider or P0 admission."""
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .conversation import _selection
from .operation_contracts import require_idle
from .procedure_agent_contracts import RenewBackgroundAgentStepCommand,RetryBlockedBackgroundAgentStepCommand
from .procedure_agent_state import authorize_agent_step
from .procedure_contracts import procedure_approval_phrase
from .tool_contracts import PROCEDURE_AGENT_OPERATION
from .runtime import PermissionDenied,VersionConflict

def _key(operation_id):
    return f"application-procedure-retry:{operation_id}"

def preview_procedure_retry(connection,identity,request):
    require_idle(connection)
    if request.request_id==request.source_operation_id:
        raise PermissionDenied("retry requires a new operation")
    uid,iid=identity.user_id,identity.instance_id
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL statement_timeout='5s'")
        _selection(cur,identity.actor,iid,identity.generation,identity.conversation_id)
        cur.execute("""SELECT a.run_id,a.step_id,a.task_id,a.run_version,a.step_version,a.task_version,
                       a.max_words,a.approved_background_epoch,a.state,o.status,o.version,o.checkpoint_ref,
                       o.claim_generation,o.updated_at,o.selection_generation,o.background_epoch
                       FROM procedure_agent_operation_authorizations a JOIN operations o
                         ON o.operation_id=a.operation_id AND o.user_id=a.user_id AND o.instance_id=a.instance_id
                       WHERE a.user_id=%s AND a.instance_id=%s AND a.operation_id=%s
                         AND a.state='AUTHORIZED' AND o.operation_type=%s AND o.origin='GOAL'
                         AND o.priority_class='P2' AND o.execution_policy='BACKGROUND_RESUMABLE'
                         AND o.effect_class='READ_ONLY' AND o.effect_status='PREPARED' AND o.result_ref IS NULL
                         AND o.selection_generation=%s AND a.approved_background_epoch=o.background_epoch""",
                    (uid,iid,request.source_operation_id,PROCEDURE_AGENT_OPERATION,identity.generation))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("no scoped approved stopped Procedure operation")
        cur.execute("""SELECT input_text FROM conversation_turns WHERE user_id=%s AND instance_id=%s
                       AND conversation_id=%s AND turn_id=%s AND selection_generation=%s AND created_at>=%s""",
                    (uid,iid,identity.conversation_id,request.evidence_turn_id,identity.generation,row["updated_at"]))
        evidence=cur.fetchone()
        if evidence is None or not request.evidence_quote.strip() or request.evidence_quote.casefold() not in evidence["input_text"].casefold():
            raise PermissionDenied("fresh exact user evidence required")
        cur.execute("SELECT background_epoch FROM persona_selection WHERE user_id=%s AND instance_id=%s",(uid,iid))
        epoch=cur.fetchone()["background_epoch"]+1
        if row["background_epoch"]>=epoch:
            raise VersionConflict("source epoch is not retired")
        values=dict(instance_id=iid,expected_generation=identity.generation,
            idempotency_key=_key(request.request_id),conversation_id=identity.conversation_id,
            evidence_turn_id=request.evidence_turn_id,evidence_quote=request.evidence_quote,
            operation_id=request.request_id,run_id=row["run_id"],step_id=row["step_id"],
            expected_run_version=row["run_version"],expected_step_version=row["step_version"],
            expected_task_version=row["task_version"],max_words=row["max_words"],expected_background_epoch=epoch)
        if row["status"]=="SUSPENDED" and row["checkpoint_ref"]==f"procedure-step:v1:{request.source_operation_id}:{row['claim_generation']}":
            cur.execute("""SELECT 1 FROM procedure_agent_checkpoints WHERE user_id=%s AND instance_id=%s
                           AND operation_id=%s AND claim_generation=%s AND checkpoint_ref=%s""",
                        (uid,iid,request.source_operation_id,row["claim_generation"],row["checkpoint_ref"]))
            if cur.fetchone() is None:
                raise VersionConflict("safe-stop checkpoint unavailable")
            command=RenewBackgroundAgentStepCommand(**values,resume_from_operation_id=request.source_operation_id,
                                                      resume_checkpoint_ref=row["checkpoint_ref"])
            route="RENEW_SAFE_STOP"
        elif row["status"]=="BLOCKED" and row["checkpoint_ref"] is None:
            command=RetryBlockedBackgroundAgentStepCommand(**values,retry_from_operation_id=request.source_operation_id,
                                                            expected_source_version=row["version"])
            route="REPLACE_BLOCKED"
        else:
            raise VersionConflict("source requires owner reconciliation, not retry")
        return {"type":"procedure_retry_preview","route":route,"instance_id":str(iid),
                "generation":identity.generation,"command":command.model_dump(mode="json"),
                "approval_phrase":procedure_approval_phrase(command),
                "source_status":row["status"],"execution_authorized":False,
                "semantics":"NEW_APPROVAL_REQUIRED; owner validation at commit; no enqueue or Background transition"}

def apply_procedure_retry(connection,identity,request):
    command=request.command
    if (command.instance_id,command.expected_generation,command.conversation_id)!=(
        identity.instance_id,identity.generation,identity.conversation_id):
        raise PermissionDenied("retry outside authenticated session scope")
    if command.idempotency_key!=_key(command.operation_id):
        raise PermissionDenied("invalid retry request identity")
    try:
        result=authorize_agent_step(connection,identity.actor,command)
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("retry owner unavailable; retry exact request") from exc
    return {"type":"procedure_retry_receipt",**result.model_dump(mode="json"),
            "source_operation_id":str(command.resume_from_operation_id if type(command) is RenewBackgroundAgentStepCommand
                                      else command.retry_from_operation_id),
            "expected_background_epoch":command.expected_background_epoch,
            "execution_authorized":False,"operation_enqueued":False}
