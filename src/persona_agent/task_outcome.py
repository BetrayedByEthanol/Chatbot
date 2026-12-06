"""Task-owned, read-only qualification of one registered AGENT result.

No status change, new scheduler, owner acceptance, tool invocation under
locks, or inference about arbitrary free-text criteria. A subsequent durable
Task completion command must revalidate all evidence at its own commit.
"""
from hashlib import sha256
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from .lifecycle import TrustedPlatformActor
from .operation_contracts import require_idle
from .procedure_agent_gate import prerequisite_snapshot
from .runtime import PermissionDenied, StaleSelection, VersionConflict
from .task_outcome_contracts import (
    AgentTaskEvidencePin, AgentTaskOutcomeAssessment, PrerequisiteEvidencePin,
    ReadAgentTaskOutcome,
)
from .tool_contracts import PROCEDURE_AGENT_OPERATION, SLOW_TOOL
from .tool_gateway import analyze_text
from .workflow_evidence import current


def _digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def read_agent_task_outcome(
    connection: Connection, actor: TrustedPlatformActor, command: ReadAgentTaskOutcome,
) -> AgentTaskOutcomeAssessment:
    """Observe the selected instance's current evidence in one DB snapshot.

    The exact deterministic computation runs after leaving the transaction.
    A MATCHED assessment is not durable Task completion, and may become stale
    immediately. No caller-supplied result, trust or verification flag enters
    the evidence read.
    """
    require_idle(connection)
    if (type(actor) is not TrustedPlatformActor
            or actor.source_id != "task.outcome_verification.v1"):
        raise PermissionDenied("Task outcome qualification requires its platform owner")
    if type(command) is not ReadAgentTaskOutcome:
        raise TypeError("expected validated Task outcome read contract")

    uid, iid = actor.user_id, command.instance_id
    criterion = command.criterion
    base = dict(task_id=command.task_id, operation_id=command.operation_id)

    def unknown(reason):
        return AgentTaskOutcomeAssessment(**base, disposition="UNKNOWN", reason=reason)

    # Repeatable read gives a consistent cross-owner view without taking
    # locks in the inverse of operation -> stage -> graph -> run/task order.
    # This is intentionally not an authoritative write fence.
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute(
                "SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
                (uid, iid),
            )
            if cur.fetchone() is None:
                raise PermissionDenied("Task outcome outside owner scope")
            cur.execute(
                "SELECT instance_id,generation FROM persona_selection WHERE user_id=%s",
                (uid,),
            )
            selected = cur.fetchone()
            if selected is None or selected["instance_id"] != iid:
                raise StaleSelection("Task outcome requires selected persona")
            cur.execute(
                "SELECT * FROM goal_tasks WHERE task_id=%s AND user_id=%s AND instance_id=%s",
                (command.task_id, uid, iid),
            )
            task = cur.fetchone()
            cur.execute(
                "SELECT * FROM operations WHERE operation_id=%s AND user_id=%s AND instance_id=%s",
                (command.operation_id, uid, iid),
            )
            op = cur.fetchone()
            if task is None or op is None or op["task_id"] != command.task_id:
                raise PermissionDenied("Task and operation evidence do not share owner scope")
            from .task_outcome_contracts import ResearchReferenceCriterion
            if isinstance(criterion,ResearchReferenceCriterion):
                from .research_task_completion import qualify_research
                return qualify_research(cur,actor,command,task,op,selected)
            if (task["executor"] != "AGENT" or task["capability"] != SLOW_TOOL
                    or task["evidence_policy"] != "OPERATION_RESULT"
                    or task["status"] != "PLANNED"):
                return unknown("UNSUPPORTED_TASK")
            if task["completion_criterion"] != criterion.render():
                return unknown("UNSUPPORTED_CRITERION")
            if (op["operation_type"] != PROCEDURE_AGENT_OPERATION
                    or op["effect_class"] != "READ_ONLY"):
                return unknown("UNSUPPORTED_TASK")
            if op["status"] != "COMPLETED" or op["effect_status"] != "CONFIRMED":
                return unknown("OPERATION_NOT_COMPLETED")

            cur.execute(
                """SELECT * FROM procedure_agent_operation_authorizations
                   WHERE operation_id=%s AND user_id=%s AND instance_id=%s AND task_id=%s""",
                (command.operation_id, uid, iid, command.task_id),
            )
            grant = cur.fetchone()
            if grant is None or grant["state"] != "RECONCILED":
                return unknown("RESULT_NOT_RECONCILED")
            expected_versions = {
                "task": grant["task_version"], "procedure_run": grant["run_version"],
                "procedure_step": grant["step_version"],
            }
            generation = op["claim_generation"]
            expected_ref = f"procedure-result:{command.operation_id}:{generation}"
            if (grant["task_version"] != task["version"] or grant["capability"] != SLOW_TOOL
                    or op["input_versions"] != expected_versions
                    or op["selection_generation"] != grant["selection_generation"]
                    or generation < 1 or op["result_ref"] != expected_ref):
                return unknown("RESULT_NOT_CURRENT")

            cur.execute(
                """SELECT r.version AS run_version,r.status AS run_status,
                          s.instruction,s.version AS step_version,s.status AS step_status,
                          s.executor,s.capability,s.last_step_event_id,
                          (SELECT count(*) FROM procedure_run_steps other
                           WHERE other.run_id=r.run_id AND other.user_id=r.user_id
                             AND other.instance_id=r.instance_id) AS step_count
                   FROM procedure_runs r JOIN procedure_run_steps s
                     ON s.run_id=r.run_id AND s.user_id=r.user_id AND s.instance_id=r.instance_id
                   WHERE r.run_id=%s AND s.step_id=%s AND r.user_id=%s
                     AND r.instance_id=%s AND r.task_id=%s""",
                (grant["run_id"], grant["step_id"], uid, iid, command.task_id),
            )
            step = cur.fetchone()
            if (step is None or step["run_status"] not in ("ACTIVE", "USER_CONFIRMED")
                    or step["step_status"] != "VERIFIED"
                    or step["step_version"] != grant["step_version"] + 1):
                return unknown("RESULT_NOT_CURRENT")
            if (step["step_count"] != 1 or step["executor"] != "AGENT"
                    or step["capability"] != SLOW_TOOL):
                return unknown("UNSUPPORTED_TASK")
            if step["instruction"] != criterion.input_text or grant["max_words"] != criterion.max_words:
                return unknown("INPUT_NOT_APPROVED")

            cur.execute(
                """SELECT se.step_event_id,se.kind,se.new_status,se.run_version,se.step_version,
                          e.event_type,e.trust_level,e.payload
                   FROM procedure_run_step_events se JOIN events e
                     ON e.event_id=se.event_id AND e.user_id=se.user_id
                     AND e.instance_id=se.instance_id
                   WHERE se.event_id=%s AND se.user_id=%s AND se.instance_id=%s
                     AND se.run_id=%s AND se.step_id=%s
                     AND se.step_event_id=%s""",
                (grant["result_event_id"], uid, iid, grant["run_id"],
                 grant["step_id"], step["last_step_event_id"]),
            )
            event = cur.fetchone()
            if (event is None or event["kind"] != "VERIFIED" or event["new_status"] != "VERIFIED"
                    or event["step_version"] != step["step_version"]
                    or event["run_version"] != grant["run_version"] + 1
                    or step["run_version"] < event["run_version"]
                    or event["event_type"] != "procedure.agent.result_accepted.v1"
                    or event["trust_level"] != "TRUSTED_PLATFORM"):
                return unknown("RESULT_NOT_CURRENT")
            expected_payload = {
                "operation_id": str(command.operation_id), "run_id": str(grant["run_id"]),
                "step_id": grant["step_id"], "step_event_id": str(event["step_event_id"]),
                "claim_generation": generation, "result_ref": expected_ref, "status": "VERIFIED",
            }
            if any(event["payload"].get(key) != value for key, value in expected_payload.items()):
                return unknown("RESULT_NOT_CURRENT")

            cur.execute(
                """SELECT result_text FROM procedure_agent_operation_results
                   WHERE operation_id=%s AND claim_generation=%s""",
                (command.operation_id, generation),
            )
            result = cur.fetchone()
            if result is None:
                return unknown("RESULT_NOT_CURRENT")
            if not all((
                current(cur, uid, iid, "task_plan", command.task_id),
                current(cur, uid, iid, "agent_grant", command.operation_id),
                current(cur, uid, iid, "run", grant["run_id"]),
                current(cur, uid, iid, "step_event", event["step_event_id"]),
            )):
                return unknown("SOURCE_STALE")
            try:
                observed = prerequisite_snapshot(cur, actor, iid, command.task_id)
            except VersionConflict:
                return unknown("PREREQUISITES_CHANGED")
            # A missing legacy pin cannot prove what was accepted at dispatch.
            if grant["task_prerequisite_confirmations"] != observed:
                return unknown("PREREQUISITES_CHANGED")

            cur.execute(
                """SELECT revision FROM historical_recall_revisions
                   WHERE user_id=%s AND instance_id=%s""", (uid, iid),
            )
            memory = cur.fetchone()
            if memory is None:
                return unknown("SOURCE_STALE")
            result_text = result["result_text"]
            proof = AgentTaskEvidencePin(
                goal_id=task["goal_id"], task_version=task["version"],
                operation_version=op["version"], claim_generation=generation,
                run_id=grant["run_id"], run_version=step["run_version"],
                step_event_id=event["step_event_id"], step_version=step["step_version"],
                selection_generation=selected["generation"], memory_revision=memory["revision"],
                criterion_sha256=_digest(criterion.render()), result_sha256=_digest(result_text),
                prerequisites=tuple(PrerequisiteEvidencePin(
                    task_id=UUID(key), confirmation_id=UUID(value),
                ) for key, value in sorted(observed.items())),
            )

    # Reuse the registered deterministic computation, not a second model or
    # arbitrary capability. Neither database locks nor transactions are held.
    matched = result_text == analyze_text(criterion.input_text, criterion.max_words)
    return AgentTaskOutcomeAssessment(
        **base, disposition="MATCHED" if matched else "MISMATCH",
        reason="CRITERION_MATCHED" if matched else "OUTPUT_MISMATCH", proof=proof,
    )
