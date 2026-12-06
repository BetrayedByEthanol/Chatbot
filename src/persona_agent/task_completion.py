"""Task-owner durable acceptance of a qualified registered AGENT outcome.

No new worker, arbitrary verifier, tool call in a transaction or permission.
The internal owner computes the deterministic match outside the write
transaction and commits only if the exact evidence remains effective.
"""
import json
from uuid import uuid4

from psycopg import Connection
from psycopg.rows import dict_row

from .goal_state import _publish
from .lifecycle import TrustedPlatformActor
from .operation_contracts import require_idle
from .runtime import IdempotencyConflict, PermissionDenied, StaleSelection, VersionConflict, _fingerprint
from .task_outcome import read_agent_task_outcome
from .task_outcome_contracts import AcceptAgentTaskOutcome, AgentTaskCompletionResult, ReadAgentTaskOutcome
from .task_state import _active_goal_chain, _confirmation_state, _graph_lock, _task
from .workflow_evidence import lock_scope


def accept_agent_task_outcome(connection: Connection, actor: TrustedPlatformActor,
                              command: AcceptAgentTaskOutcome) -> AgentTaskCompletionResult:
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor or actor.source_id!="task.outcome_verification.v1":
        raise PermissionDenied("Task completion requires its platform owner")
    if type(command) is not AcceptAgentTaskOutcome:
        raise TypeError("expected validated Task completion command")
    uid,iid=actor.user_id,command.instance_id
    fingerprint=_fingerprint(command)
    receipt=uuid4()
    # Read and compute outside the write transaction. The caller cannot
    # supply a MATCHED assertion, proof or result. Replays use the stored
    # receipt after scope/selection validation, not a new interpretation.
    assessment=read_agent_task_outcome(connection,actor,ReadAgentTaskOutcome(
        instance_id=iid,task_id=command.task_id,operation_id=command.operation_id,
        criterion=command.criterion,
    ))
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT instance_id,generation FROM persona_selection WHERE user_id=%s FOR SHARE",
                (uid,),
            )
            selected=cur.fetchone()
            if (selected is None or selected["instance_id"]!=iid
                    or selected["generation"]!=command.expected_generation):
                raise StaleSelection("Task acceptance requires selected persona generation")
            cur.execute(
                """INSERT INTO command_receipts(receipt_id,user_id,instance_id,command_type,
                     idempotency_key,request_fingerprint)
                   VALUES (%s,%s,%s,'goal.task.agent_completion.accept.v1',%s,%s)
                   ON CONFLICT (user_id,instance_id,command_type,idempotency_key)
                   DO NOTHING RETURNING receipt_id""",
                (receipt,uid,iid,command.idempotency_key,fingerprint),
            )
            if cur.fetchone() is None:
                cur.execute(
                    """SELECT request_fingerprint,result_json FROM command_receipts
                       WHERE user_id=%s AND instance_id=%s
                         AND command_type='goal.task.agent_completion.accept.v1'
                         AND idempotency_key=%s""",
                    (uid,iid,command.idempotency_key),
                )
                prior=cur.fetchone()
                if prior is None or prior["request_fingerprint"]!=fingerprint or prior["result_json"] is None:
                    raise IdempotencyConflict("Task completion idempotency key conflict")
                return AgentTaskCompletionResult.model_validate(prior["result_json"]).model_copy(
                    update={"replayed":True})
            proof=assessment.proof
            if assessment.disposition!="MATCHED" or proof is None:
                raise VersionConflict("Task criterion not qualified: "+assessment.reason)
            if (proof.task_version!=command.expected_task_version
                    or proof.selection_generation!=command.expected_generation):
                raise VersionConflict("Task completion proof version changed")
            from .task_outcome_contracts import ResearchTaskEvidencePin
            if isinstance(proof,ResearchTaskEvidencePin):
                from .research_task_completion import accept_research
                result=accept_research(cur,actor,command,proof,selected,receipt)
                cur.execute(
                    """UPDATE command_receipts SET event_id=%s,result_json=%s::jsonb
                       WHERE receipt_id=%s""",
                    (result.event_id,result.model_dump_json(),receipt))
                return result
            # Scope -> graph -> run -> task, consistent with P0 owner gates.
            # The terminal P0 result and reconciled stage have no further
            # execution transitions; the SQL eligibility check pins both.
            _graph_lock(cur,actor,iid)
            cur.execute(
                """SELECT version,status,task_id FROM procedure_runs
                   WHERE run_id=%s AND user_id=%s AND instance_id=%s FOR SHARE""",
                (proof.run_id,uid,iid),
            )
            run=cur.fetchone()
            if (run is None or run["task_id"]!=command.task_id
                    or run["version"]!=proof.run_version
                    or run["status"] not in ("ACTIVE","USER_CONFIRMED")):
                raise VersionConflict("Task completion run changed")
            task=_task(cur,actor,iid,command.task_id)
            if (task["version"]!=proof.task_version or task["status"]!="PLANNED"
                    or task["suspended"] or task["goal_id"]!=proof.goal_id):
                raise VersionConflict("Task completion target changed")
            _active_goal_chain(cur,actor,iid,task["goal_id"])
            cur.execute(
                """SELECT step_id FROM procedure_run_step_events
                   WHERE step_event_id=%s AND run_id=%s AND user_id=%s AND instance_id=%s""",
                (proof.step_event_id,proof.run_id,uid,iid),
            )
            step=cur.fetchone()
            if step is None:
                raise VersionConflict("Task completion step evidence changed")
            unmet,effective,direct,ids=_confirmation_state(cur,actor,iid,[command.task_id])
            pins={pin.task_id:pin.confirmation_id for pin in proof.prerequisites}
            actual={p:ids.get(p) for p in direct.get(command.task_id,())}
            if (unmet.get(command.task_id) or actual!=pins
                    or any(not effective.get(p) for p in actual)):
                raise VersionConflict("Task completion prerequisite evidence changed")
            completion_id=uuid4()
            version=task["version"]+1
            event=_publish(cur,actor,iid,"goal.task.agent_verified.v1",{
                "task_id":str(command.task_id),"completion_id":str(completion_id),
                "operation_id":str(command.operation_id),"task_version":version,
                "claim_generation":proof.claim_generation,"step_event_id":str(proof.step_event_id),
                "criterion_sha256":proof.criterion_sha256,"result_sha256":proof.result_sha256,
                "epistemic_status":"AGENT_VERIFIED","dispatch_authorized":False,
                "goal_completion_changed":False,
            },receipt)
            cur.execute(
                """INSERT INTO task_agent_completions(
                     completion_id,task_id,goal_id,user_id,instance_id,task_version,
                     operation_id,operation_version,claim_generation,run_id,run_version,
                     step_id,step_event_id,step_version,selection_generation,memory_revision,
                     criterion_sha256,result_sha256,event_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (completion_id,command.task_id,task["goal_id"],uid,iid,version,
                 command.operation_id,proof.operation_version,proof.claim_generation,
                 proof.run_id,proof.run_version,step["step_id"],proof.step_event_id,
                 proof.step_version,proof.selection_generation,proof.memory_revision,
                 proof.criterion_sha256,proof.result_sha256,event),
            )
            for predecessor,evidence_id in sorted(pins.items(),key=lambda x:str(x[0])):
                cur.execute(
                    """INSERT INTO task_confirmation_prerequisites(
                         confirmation_id,task_id,prerequisite_task_id,
                         prerequisite_confirmation_id,user_id,instance_id)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (completion_id,command.task_id,predecessor,evidence_id,uid,iid),
                )
            cur.execute(
                """UPDATE goal_tasks SET status='AGENT_VERIFIED',exclusive_only=false,
                     version=%s,updated_at=clock_timestamp()
                   WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
                (version,command.task_id,uid,iid),
            )
            # Last controlled write boundary: serialize with Memory source
            # changes and re-evaluate the exact proof and transitive DAG.
            # No registered computation, tool or model runs under locks.
            lock_scope(cur,uid,iid)
            cur.execute(
                """SELECT revision FROM historical_recall_revisions
                   WHERE user_id=%s AND instance_id=%s""",(uid,iid),
            )
            if cur.fetchone()["revision"]!=proof.memory_revision:
                raise VersionConflict("Task completion evidence revision changed")
            _,effective,_,_=_confirmation_state(cur,actor,iid,[command.task_id])
            if not effective.get(command.task_id):
                raise VersionConflict("Task completion evidence requires reassessment")
            result=AgentTaskCompletionResult(task_id=command.task_id,completion_id=completion_id,
                                             version=version,event_id=event)
            cur.execute(
                """UPDATE command_receipts SET event_id=%s,result_json=%s::jsonb
                   WHERE receipt_id=%s""",(event,json.dumps(result.model_dump(mode="json")),receipt),
            )
            return result
