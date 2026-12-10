"""P3-02 goal-owned task graph: authorization, CAS, DAG and read-only readiness.

No tool dispatch or agent-side verification. A task is never completed because
the agent narrated a step or the user reported doing it.
"""
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_state import _goal, _publish, _read_selected, _selected, _source
from .operation_contracts import require_idle
from .runtime import (
    IdempotencyConflict, PermissionDenied, StaleSelection, VersionConflict,
    _fingerprint,
)
from .task_contracts import (
    AddTaskDependencyCommand, CancelTaskCommand, ConfirmCancellationProvenanceCommand,
    ConfirmUserTaskCommand,
    CorrectTaskOutcomeCommand, CreateTaskCommand, CreateRecurringTaskCommand, CreateGoalDrivenResearchTaskCommand, ReportTaskOutcomeCommand,
    SetTaskPriorityCommand, ReopenVerifiedAgentTaskCommand, TaskCommandResult, TaskUserCommand, TaskView, TaskRecurringWindow,
    task_approval_phrase,
)

from .workflow_evidence import lock_scope,require_command_source

# Lifetime budget for ordinary (unwindowed) tasks; also the bounded list size.
# Recurring slots have their own per-cycle target and one-unresolved gate.
MAX_TASKS_PER_GOAL = 64
MAX_DEPENDENCIES_PER_TASK = 16


def _task_clock(cur) -> datetime:
    """One authoritative UTC clock for task/window admission and projections."""
    cur.execute("SELECT clock_timestamp() AS now")
    return cur.fetchone()["now"].astimezone(timezone.utc)


def require_current_recurring_window(cur, actor: TrustedActor, instance_id: UUID,
                                     task_id: UUID) -> None:
    """Task-owner gate for starting new work, not for admitting evidence."""
    cur.execute(
        """SELECT window_start,window_end,window_start_at,window_end_at FROM goal_recurring_task_slots
           WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
        (task_id,actor.user_id,instance_id),
    )
    slot=cur.fetchone()
    if slot is not None:
        now=_task_clock(cur)
        current=(slot["window_start_at"]<=now<slot["window_end_at"]
                 if slot["window_start_at"] is not None
                 else slot["window_start"]<=now.date()<slot["window_end"])
        if not current:
            raise VersionConflict("recurring task window closed; new work not actionable")


def _approval(cur, actor: TrustedActor, command: TaskUserCommand, source: dict) -> None:
    """Require a separate exact action-specific user confirmation."""
    if command.approval_turn_id is None or command.approval_turn_id == command.evidence_turn_id:
        raise PermissionDenied("task change requires separate user approval")
    cur.execute(
        """SELECT input_text,created_at FROM conversation_turns
           WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
             AND turn_id=%s""",
        (actor.user_id, command.instance_id,
         command.conversation_id, command.approval_turn_id),
    )
    row = cur.fetchone()
    if (row is None or row["input_text"].strip() != task_approval_phrase(command)
        or row["created_at"] < source["created_at"]
        or row["created_at"] > source["created_at"] + timedelta(days=1)):
        raise PermissionDenied("task approval is not bound to the proposed action")


def _graph_lock(cur, actor: TrustedActor, instance_id: UUID) -> None:
    """Serialize graph/priority and user-confirmation edits within one persona.

    No lock is held across model/tool work. Independent goal creation and
    non-graph state updates retain the existing domain-owned concurrency.
    """
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"p3-task-dag:{actor.user_id}:{instance_id}",))


def _task(cur, actor: TrustedActor, instance_id: UUID, task_id: UUID,
          *, lock: str = "UPDATE") -> dict:
    if lock not in ("UPDATE", "SHARE"):
        raise ValueError("invalid task row lock")
    cur.execute(
        f"""SELECT * FROM goal_tasks WHERE task_id=%s
           AND user_id=%s AND instance_id=%s FOR {lock}""",
        (task_id, actor.user_id, instance_id),
    )
    row = cur.fetchone()
    if row is None:
        raise PermissionDenied("task outside user/persona scope")
    return row



def _active_goal_chain(cur, actor: TrustedActor, instance_id: UUID,
                       goal_id: UUID) -> None:
    """Lock the full immutable parent chain to fence concurrent pauses.

    P3-01 status edits use FOR UPDATE on a goal row. FOR SHARE on every
    ancestor holds its ACTIVE status through this short task transaction.
    """
    cur.execute(
        """WITH RECURSIVE chain AS (
             SELECT goal_id,parent_goal_id FROM goal_records
             WHERE goal_id=%s AND user_id=%s AND instance_id=%s
             UNION ALL
             SELECT g.goal_id,g.parent_goal_id FROM goal_records g
             JOIN chain c ON g.goal_id=c.parent_goal_id
             WHERE g.user_id=%s AND g.instance_id=%s
           ) SELECT goal_id FROM chain""",
        (goal_id,actor.user_id,instance_id,actor.user_id,instance_id),
    )
    ids=tuple(row["goal_id"] for row in cur.fetchall())
    if not ids:
        raise PermissionDenied("goal outside user/persona scope")
    cur.execute(
        """SELECT goal_id,status FROM goal_records
           WHERE goal_id=ANY(%s) AND user_id=%s AND instance_id=%s
           ORDER BY goal_id FOR SHARE""",
        (list(ids),actor.user_id,instance_id),
    )
    chain=cur.fetchall()
    if len(chain)!=len(ids) or any(row["status"]!="ACTIVE" for row in chain):
        raise VersionConflict("goal or ancestor paused or abandoned")


def _require_goal_not_achieved(cur,actor,instance_id,task_id):
    """New guided work / exclusive priority cannot bypass a closed Goal.
    Historical corrections remain available. Closure is currently leaf-only.
    """
    cur.execute(
        """SELECT g.status FROM goal_records g JOIN goal_tasks t
             ON t.goal_id=g.goal_id AND t.user_id=g.user_id AND t.instance_id=g.instance_id
           WHERE t.task_id=%s AND t.user_id=%s AND t.instance_id=%s FOR SHARE OF g""",
        (task_id,actor.user_id,instance_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("Task goal outside authenticated scope")
    if row["status"]=="ACHIEVED":
        raise VersionConflict("Goal is closed; explicit reopening required")


def _would_cycle(cur, actor: TrustedActor, instance_id: UUID,
                 task_id: UUID, predecessor: UUID) -> bool:
    """Test reachability across prerequisites and current RUN_AFTER edges."""
    cur.execute(
        """WITH RECURSIVE reachable(id) AS (
             SELECT %s::uuid
             UNION
             SELECT edge.prereq FROM reachable r
             CROSS JOIN LATERAL (
               SELECT d.prerequisite_task_id AS prereq
                 FROM task_dependencies d
                 WHERE d.task_id=r.id AND d.user_id=%s AND d.instance_id=%s
               UNION
               SELECT t.run_after_task_id
                 FROM goal_tasks t
                 WHERE t.task_id=r.id AND t.user_id=%s AND t.instance_id=%s
                   AND t.run_after_task_id IS NOT NULL
             ) edge
           ) SELECT EXISTS(SELECT 1 FROM reachable WHERE id=%s) AS cycle""",
        (predecessor,actor.user_id,instance_id,actor.user_id,instance_id,task_id),
    )
    return cur.fetchone()["cycle"]


def _latest_report(cur, actor: TrustedActor, instance_id: UUID,
                   task_id: UUID) -> dict | None:
    """Order report evidence by durable event sequence, not timestamp.

    Task row locking and the persona graph lock serialize mutations.
    The goal journal's stream_sequence is unique and increasing for reports.
    """
    cur.execute(
        """SELECT r.report_id,r.report,
                  workflow_task_report_current(r.user_id,r.instance_id,r.report_id) AS source_current
           FROM task_outcome_reports r
           JOIN events e ON e.event_id=r.event_id
           WHERE r.task_id=%s AND r.user_id=%s AND r.instance_id=%s
           ORDER BY e.stream_sequence DESC LIMIT 1""",
        (task_id,actor.user_id,instance_id),
    )
    return cur.fetchone()


def _confirmation_state(cur, actor: TrustedActor, instance_id: UUID,
                        task_ids: list[UUID]):
    """Compute effective completion and pinned direct prerequisites.

    The transitive DAG closure checks both USER and AGENT completion evidence
    against the *same* prerequisite completion IDs it observed. The legacy
    confirmation field names retain their wire/storage compatibility.
    Returns (unmet_by_root, effective_by_task, edges_by_task, latest_ids).
    """
    return _confirmation_state_for_scope(cur,actor.user_id,instance_id,task_ids)


def _confirmation_state_for_scope(cur,user_id: UUID,instance_id: UUID,task_ids: list[UUID]):
    """Existing completion predicate for a caller with an authenticated scope."""
    if not task_ids:
        return {}, {}, {}, {}
    cur.execute(
        """WITH RECURSIVE closure(root_id,node_id) AS (
             SELECT task_id,task_id FROM goal_tasks
             WHERE task_id=ANY(%s) AND user_id=%s AND instance_id=%s
             UNION
             SELECT c.root_id,edge.predecessor_id
             FROM closure c JOIN (
                  SELECT task_id,prerequisite_task_id AS predecessor_id,
                         user_id,instance_id FROM task_dependencies
                  UNION ALL
                  SELECT task_id,run_after_task_id AS predecessor_id,
                         user_id,instance_id
                  FROM goal_tasks WHERE run_after_task_id IS NOT NULL
             ) edge ON edge.task_id=c.node_id
             WHERE edge.user_id=%s AND edge.instance_id=%s
           ) SELECT root_id,node_id FROM closure""",
        (task_ids,user_id,instance_id,user_id,instance_id),
    )
    closure: dict[UUID,set[UUID]]={}
    for row in cur.fetchall():
        closure.setdefault(row["root_id"],set()).add(row["node_id"])
    nodes=set().union(*closure.values()) if closure else set()
    if len(nodes)>4096:
        raise VersionConflict("task dependency closure exceeds bounded evaluation")
    node_ids=list(nodes)
    cur.execute(
        """SELECT task_id,status,run_after_task_id FROM goal_tasks
           WHERE task_id=ANY(%s) AND user_id=%s AND instance_id=%s""",
        (node_ids,user_id,instance_id),
    )
    node_rows=cur.fetchall()
    statuses={row["task_id"]:row["status"] for row in node_rows}
    direct: dict[UUID,set[UUID]]={}
    for row in node_rows:
        if row["run_after_task_id"] is not None:
            direct.setdefault(row["task_id"],set()).add(row["run_after_task_id"])
    cur.execute(
        """SELECT task_id,prerequisite_task_id FROM task_dependencies
           WHERE task_id=ANY(%s) AND user_id=%s AND instance_id=%s""",
        (node_ids,user_id,instance_id),
    )
    for row in cur.fetchall():
        direct.setdefault(row["task_id"],set()).add(row["prerequisite_task_id"])
    cur.execute(
        """SELECT DISTINCT ON (task_id) task_id,completion_id AS confirmation_id,kind,
                  CASE WHEN kind='USER_CONFIRMED'
                       THEN workflow_task_confirmation_current(user_id,instance_id,completion_id)
                       ELSE workflow_agent_task_completion_current(user_id,instance_id,completion_id)
                  END AS source_current
           FROM task_completion_identities
           WHERE task_id=ANY(%s) AND user_id=%s AND instance_id=%s
           ORDER BY task_id,task_version DESC""",
        (node_ids,user_id,instance_id),
    )
    confirmation_rows=cur.fetchall()
    confirmations={row["task_id"]:row["confirmation_id"] for row in confirmation_rows}
    eligible_confirmations={row["task_id"] for row in confirmation_rows
                            if row["source_current"] and row["kind"]==statuses.get(row["task_id"])}
    snapshots: dict[UUID,dict[UUID,UUID]]={}
    if confirmations:
        cur.execute(
            """SELECT confirmation_id,prerequisite_task_id,
                      prerequisite_confirmation_id
               FROM task_confirmation_prerequisites
               WHERE confirmation_id=ANY(%s) AND user_id=%s AND instance_id=%s""",
            (list(confirmations.values()),user_id,instance_id),
        )
        for row in cur.fetchall():
            snapshots.setdefault(row["confirmation_id"],{})[
                row["prerequisite_task_id"]
            ]=row["prerequisite_confirmation_id"]
    effective: dict[UUID,bool]={}
    visiting: set[UUID]=set()

    def valid(node_id: UUID) -> bool:
        if node_id in effective:
            return effective[node_id]
        if node_id in visiting:
            raise VersionConflict("task dependency cycle detected during evaluation")
        if statuses.get(node_id) not in ("USER_CONFIRMED","AGENT_VERIFIED"):
            effective[node_id]=False
            return False
        visiting.add(node_id)
        confirmation_id=confirmations.get(node_id)
        pinned=snapshots.get(confirmation_id,{})
        ok=confirmation_id is not None and node_id in eligible_confirmations
        for predecessor in direct.get(node_id,()):
            if (not valid(predecessor)
                or pinned.get(predecessor)!=confirmations.get(predecessor)):
                ok=False
        visiting.remove(node_id)
        effective[node_id]=ok
        return ok

    unmet: dict[UUID,tuple[UUID,...]]={}
    for root,ancestors in closure.items():
        invalid=set()
        for node in ancestors:
            if node!=root and not valid(node):
                invalid.add(node)
            if statuses.get(node) in ("USER_CONFIRMED","AGENT_VERIFIED"):
                pinned=snapshots.get(confirmations.get(node),{})
                for predecessor in direct.get(node,()):
                    if pinned.get(predecessor)!=confirmations.get(predecessor):
                        invalid.add(predecessor)
        unmet[root]=tuple(sorted(invalid,key=str))
        valid(root)
    return unmet,effective,direct,confirmations


def _graph_read_lock(cur, actor: TrustedActor, instance_id: UUID) -> None:
    return _graph_read_lock_for_scope(cur,actor.user_id,instance_id)


def _graph_read_lock_for_scope(cur,user_id,instance_id):
    """Keep multi-query DAG projections consistent with graph/status writes."""
    cur.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))",
                (f"p3-task-dag:{user_id}:{instance_id}",))



def _command(connection: Connection, actor: TrustedActor,
             command: TaskUserCommand, command_type: str, apply) -> TaskCommandResult:
    require_idle(connection)
    _require_actor(actor)
    receipt_id = uuid4()
    fingerprint = _fingerprint(command)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s""",
                (actor.user_id, command.instance_id),
            )
            if cur.fetchone() is None:
                raise PermissionDenied("task command outside persona scope")
            cur.execute(
                """INSERT INTO command_receipts(
                     receipt_id,user_id,instance_id,command_type,
                     idempotency_key,request_fingerprint
                   ) VALUES (%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (user_id,instance_id,command_type,idempotency_key)
                   DO NOTHING RETURNING receipt_id""",
                (receipt_id,actor.user_id,command.instance_id,command_type,
                 command.idempotency_key,fingerprint),
            )
            if cur.fetchone() is None:
                cur.execute(
                    """SELECT request_fingerprint,result_json FROM command_receipts
                       WHERE user_id=%s AND instance_id=%s
                         AND command_type=%s AND idempotency_key=%s""",
                    (actor.user_id,command.instance_id,command_type,command.idempotency_key),
                )
                prior=cur.fetchone()
                if prior is None or prior["request_fingerprint"]!=fingerprint or prior["result_json"] is None:
                    raise IdempotencyConflict("task command idempotency key conflict")
                return TaskCommandResult.model_validate(prior["result_json"]).model_copy(
                    update={"replayed":True},
                )
            _selected(cur,actor,command)
            source=_source(cur,actor,command)
            _approval(cur,actor,command,source)
            result=apply(cur,receipt_id)
            # Do not gate corrections, cancellation or priority decisions on
            # old evidence. Only admissions of a plan/report/confirmation.
            if isinstance(command,(CreateTaskCommand,ReportTaskOutcomeCommand,ConfirmUserTaskCommand,
                                   ReopenVerifiedAgentTaskCommand)):
                lock_scope(cur,actor.user_id,command.instance_id)
                require_command_source(cur,actor,command)
                if isinstance(command,ConfirmUserTaskCommand):
                    _,effective,_,_=_confirmation_state(cur,actor,command.instance_id,[command.task_id])
                    if not effective.get(command.task_id):
                        raise VersionConflict("task confirmation source or prerequisite evidence changed")
            cur.execute(
                """UPDATE command_receipts SET event_id=%s,result_json=%s::jsonb
                   WHERE receipt_id=%s""",
                (result.event_id,json.dumps(result.model_dump(mode="json")),receipt_id),
            )
            return result


def create_task(connection: Connection, actor: TrustedActor,
                command: CreateTaskCommand) -> TaskCommandResult:
    def apply(cur, receipt):
        recurring=isinstance(command,CreateRecurringTaskCommand)
        goal_research=isinstance(command,CreateGoalDrivenResearchTaskCommand)
        # Dependency achievement can consult Task evidence. Fence that
        # graph before the relationship graph and all Goal rows. Ordinary
        # task admissions share the graph fence; recurring allocation keeps
        # its existing exclusive fence.
        from .goal_dependency_readiness import lock_dependency_admission,require_dependency_admission
        if recurring:
            _graph_lock(cur,actor,command.instance_id)
        else:
            _graph_read_lock(cur,actor,command.instance_id)
        if goal_research:
            from .goal_research_proposal import lock_proposal_inputs,validate_proposal
            research_inputs=lock_proposal_inputs(cur,actor,command.instance_id,command.goal_id)
        lineage,dependency_context=lock_dependency_admission(
            cur,actor,command.instance_id,command.goal_id)
        if any(g["status"]!="ACTIVE" for g in lineage):
            raise VersionConflict("goal or ancestor paused, abandoned or changed")
        goal=lineage[0]
        if goal["version"]!=command.expected_goal_version:
            raise VersionConflict("goal changed during task creation")
        if goal_research:
            research_proposal=validate_proposal(cur,actor,command,lineage,research_inputs)
        if recurring:
            from .goal_cycle import validate_recurring_task
            recurring_plan=validate_recurring_task(cur,actor,goal,command)
            local_calendar=recurring_plan.calendar_timezone!="UTC"
        else:
            # Ordinary work retains its lifetime cap, including cancelled
            # rows. Approved recurring slots have their own owner-validated
            # cycle bound and must not consume this independent budget.
            cur.execute(
                """SELECT count(*) AS n FROM (
                     SELECT 1 FROM goal_tasks t
                     WHERE t.user_id=%s AND t.instance_id=%s AND t.goal_id=%s
                       AND NOT EXISTS (
                           SELECT 1 FROM goal_recurring_task_slots s
                           WHERE s.task_id=t.task_id AND s.goal_id=t.goal_id
                             AND s.user_id=t.user_id AND s.instance_id=t.instance_id
                       )
                     LIMIT %s
                   ) AS ordinary""",
                (actor.user_id,command.instance_id,command.goal_id,MAX_TASKS_PER_GOAL),
            )
            if cur.fetchone()["n"]>=MAX_TASKS_PER_GOAL:
                raise VersionConflict("task count budget exhausted")
        event=_publish(cur,actor,command.instance_id,"goal.task.created.v1",{
            "task_id":str(command.task_id),"goal_id":str(command.goal_id),
            "executor":command.executor,
            "approval_turn_id":str(command.approval_turn_id),
            **({"research_proposal_sha256":research_proposal.snapshot_sha256,
                "research_reason":research_proposal.reason,
                "learning_id":str(research_proposal.learning_id) if research_proposal.learning_id else None}
               if goal_research else {}),
            **({"recurring_window_start":command.window_start.isoformat(),
                "recurring_window_end":command.window_end.isoformat(),
                "recurring_ordinal":command.ordinal} if recurring else {}),
            **({"recurring_calendar_timezone":recurring_plan.calendar_timezone,
                "recurring_window_start_at":recurring_plan.window_start_at.isoformat(),
                "recurring_window_end_at":recurring_plan.window_end_at.isoformat()}
               if recurring and local_calendar else {}),
        },receipt)
        cur.execute(
            """INSERT INTO goal_tasks(
                 task_id,goal_id,user_id,instance_id,title,
                 action_description,completion_criterion,evidence_requirement,
                 executor,evidence_policy,capability,
                 source_conversation_id,source_turn_id,approval_turn_id,event_id
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (command.task_id,command.goal_id,actor.user_id,command.instance_id,
             command.title.strip(),command.action_description.strip(),
             command.completion_criterion.strip(),
             command.evidence_requirement.strip(),command.executor,
             "USER_CONFIRMATION" if command.executor=="USER" else "OPERATION_RESULT",
             command.capability,command.conversation_id,command.evidence_turn_id,
             command.approval_turn_id,event),
        )
        if recurring:
            cur.execute(
                """INSERT INTO goal_recurring_task_slots(
                       task_id,goal_id,user_id,instance_id,window_start,window_end,ordinal,event_id,
                       calendar_timezone,window_start_at,window_end_at
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (command.task_id,command.goal_id,actor.user_id,command.instance_id,
                 command.window_start,command.window_end,command.ordinal,event,
                 recurring_plan.calendar_timezone if local_calendar else None,
                 recurring_plan.window_start_at if local_calendar else None,
                 recurring_plan.window_end_at if local_calendar else None),
            )
        cur.execute(
            """UPDATE goal_records SET version=version+1,updated_at=clock_timestamp()
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s""",
            (command.goal_id,actor.user_id,command.instance_id),
        )
        # All owner writes are complete. Recheck the root's transitive
        # prerequisites under the same late Memory fence used by the
        # outer command source check. A denial rolls back the plan, slot,
        # Goal version, event, outbox and receipt together.
        lock_scope(cur,actor.user_id,command.instance_id)
        require_dependency_admission(cur,actor,dependency_context)
        if goal_research:
            # Re-evaluate the exact pre-creation Goal and learning evidence,
            # ignoring only the new Task in this transaction. No new locks.
            validate_proposal(cur,actor,command,lineage,research_inputs,ignore_task_id=command.task_id)
        if recurring:
            # Recheck the approved draft/evidence for either calendar at
            # the late Memory fence, excluding only the new slot in this
            # uncommitted transaction. Preserve legacy UTC storage/hash.
            validate_recurring_task(cur,actor,goal,command,ignore_task_id=command.task_id)
        return TaskCommandResult(task_id=command.task_id,version=1,
                                 event_id=event,action="TASK_CREATED")
    return _command(connection,actor,command,
        "goal.task.create.recurring.v1" if isinstance(command,CreateRecurringTaskCommand)
        else "goal.task.create.v1",apply)


def add_task_dependency(connection: Connection, actor: TrustedActor,
                        command: AddTaskDependencyCommand) -> TaskCommandResult:
    """Persist a scoped prerequisite; reject cross-persona and mixed-edge cycles."""
    def apply(cur,receipt):
        # A single per-persona graph transaction lock prevents write-skew
        # across different target goals and RUN_AFTER priority changes.
        _graph_lock(cur,actor,command.instance_id)
        task=_task(cur,actor,command.instance_id,command.task_id)
        goal=_goal(cur,actor,command.instance_id,task["goal_id"])
        if goal["version"]!=command.expected_goal_version:
            raise VersionConflict("goal graph version changed")
        if task["status"]!="PLANNED":
            raise VersionConflict("cannot add dependency to reported or completed work")
        _active_goal_chain(cur,actor,command.instance_id,task["goal_id"])
        other=_task(cur,actor,command.instance_id,command.prerequisite_task_id,lock="SHARE")
        if other["status"]=="CANCELLED":
            raise VersionConflict("cancelled task cannot serve as a new prerequisite")
        _active_goal_chain(cur,actor,command.instance_id,other["goal_id"])
        cur.execute("SELECT count(*) AS n FROM task_dependencies WHERE task_id=%s",
                    (command.task_id,))
        if cur.fetchone()["n"]>=MAX_DEPENDENCIES_PER_TASK:
            raise VersionConflict("dependency fan-in limit")
        cur.execute(
            """SELECT 1 FROM task_dependencies
               WHERE task_id=%s AND prerequisite_task_id=%s""",
            (command.task_id,command.prerequisite_task_id),
        )
        if cur.fetchone() is not None:
            raise VersionConflict("duplicate dependency")
        if _would_cycle(cur,actor,command.instance_id,
                        command.task_id,command.prerequisite_task_id):
            raise VersionConflict("dependency cycle")
        event=_publish(cur,actor,command.instance_id,"goal.task.dependency.added.v1",{
            "task_id":str(command.task_id),
            "prerequisite_task_id":str(command.prerequisite_task_id),
            "approval_turn_id":str(command.approval_turn_id),
        },receipt)
        cur.execute(
            """INSERT INTO task_dependencies(
                 task_id,prerequisite_task_id,goal_id,user_id,instance_id,event_id
               ) VALUES (%s,%s,%s,%s,%s,%s)""",
            (command.task_id,command.prerequisite_task_id,task["goal_id"],
             actor.user_id,command.instance_id,event),
        )
        cur.execute(
            """UPDATE goal_records SET version=version+1,updated_at=clock_timestamp()
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s""",
            (task["goal_id"],actor.user_id,command.instance_id),
        )
        cur.execute(
            """UPDATE goal_tasks SET version=version+1,updated_at=clock_timestamp()
               WHERE task_id=%s RETURNING version""",(command.task_id,),
        )
        return TaskCommandResult(task_id=command.task_id,
                                 version=cur.fetchone()["version"],
                                 event_id=event,action="DEPENDENCY_ADDED")
    return _command(connection,actor,command,"goal.task.dependency.add.v1",apply)


def _cancel_task_in_transaction(cur,actor,instance_id,task_id,expected_version,receipt,*,source_detail,administrative=False):
    """Task owner cancellation; the caller owns the exact approval transaction."""
    _graph_lock(cur,actor,instance_id)
    task=_task(cur,actor,instance_id,task_id)
    if task["version"]!=expected_version:
        raise VersionConflict("task changed")
    if task["status"] in ("CANCELLED","USER_CONFIRMED","AGENT_VERIFIED"):
        raise VersionConflict("confirmed or cancelled task cannot be cancelled")
    event=_publish(cur,actor,instance_id,
        "goal.task.admin.cancelled.v1" if administrative else "goal.task.cancelled.v1",
        {"task_id":str(task_id),**source_detail},receipt)
    cur.execute(
        """UPDATE goal_tasks SET status='CANCELLED',exclusive_only=false,
             version=version+1,updated_at=clock_timestamp()
           WHERE task_id=%s AND user_id=%s AND instance_id=%s RETURNING version""",
        (task_id,actor.user_id,instance_id))
    return TaskCommandResult(task_id=task_id,version=cur.fetchone()["version"],
                             event_id=event,action="TASK_CANCELLED")


def cancel_task(connection: Connection, actor: TrustedActor,
                command: CancelTaskCommand) -> TaskCommandResult:
    """Explicit cancellation of planned/reported work; not an operation stop."""
    def apply(cur,receipt):
        return _cancel_task_in_transaction(cur,actor,command.instance_id,command.task_id,
            command.expected_task_version,receipt,source_detail={
                "source_turn_id":str(command.evidence_turn_id),
                "approval_turn_id":str(command.approval_turn_id)})
    return _command(connection,actor,command,"goal.task.cancel.v1",apply)


def confirm_legacy_cancellation_provenance(
    connection: Connection, actor: TrustedActor,
    command: ConfirmCancellationProvenanceCommand,
) -> TaskCommandResult:
    """User-authenticated proof for a legacy cancellation without source ID.

    The original cancellation is never retried or rewritten. A fresh source
    attestation and distinct exact approval identify a historical original
    turn, recorded in Task-owned append-only evidence and an outbox event.
    """
    def apply(cur, receipt):
        cur.execute(
            """SELECT e.event_id,e.recorded_at,t.version
               FROM events e
               JOIN goal_tasks t ON t.user_id=e.user_id AND t.instance_id=e.instance_id
                AND t.task_id=%s AND t.status='CANCELLED'
               WHERE e.event_id=%s AND e.user_id=%s AND e.instance_id=%s
                 AND e.event_type='goal.task.cancelled.v1'
                 AND e.trust_level='AUTHENTICATED_USER'
                 AND e.payload->>'task_id'=%s
                 AND e.payload->>'source_turn_id' IS NULL
               FOR SHARE OF t""",
            (command.task_id,command.original_cancel_event_id,actor.user_id,
             command.instance_id,str(command.task_id)),
        )
        original=cur.fetchone()
        if original is None or original["version"]!=command.expected_task_version:
            raise VersionConflict("original legacy cancellation/version not verified")
        cur.execute(
            """SELECT created_at FROM conversation_turns
               WHERE user_id=%s AND instance_id=%s
                 AND conversation_id=%s AND turn_id=%s""",
            (actor.user_id,command.instance_id,command.original_conversation_id,
             command.original_source_turn_id),
        )
        turn=cur.fetchone()
        if turn is None or turn["created_at"]>original["recorded_at"]:
            raise PermissionDenied("historical source was not available when task was cancelled")
        cur.execute(
            """SELECT 1 FROM task_cancellation_provenance
               WHERE original_cancel_event_id=%s""",
            (command.original_cancel_event_id,),
        )
        if cur.fetchone() is not None:
            raise VersionConflict("legacy cancellation already has owner-confirmed provenance")
        event=_publish(
            cur,actor,command.instance_id,
            "goal.task.cancellation.provenance_confirmed.v1",{
                "task_id":str(command.task_id),
                "original_cancel_event_id":str(command.original_cancel_event_id),
                "original_source_turn_id":str(command.original_source_turn_id),
                "attestation_turn_id":str(command.evidence_turn_id),
                "approval_turn_id":str(command.approval_turn_id),
            },receipt,
        )
        cur.execute(
            """INSERT INTO task_cancellation_provenance(
                 original_cancel_event_id,user_id,instance_id,task_id,
                 original_conversation_id,original_source_turn_id,
                 attestation_conversation_id,attestation_turn_id,
                 approval_turn_id,proof_event_id
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (command.original_cancel_event_id,actor.user_id,command.instance_id,
             command.task_id,command.original_conversation_id,
             command.original_source_turn_id,command.conversation_id,
             command.evidence_turn_id,command.approval_turn_id,event),
        )
        return TaskCommandResult(
            task_id=command.task_id,version=original["version"],event_id=event,
            action="CANCELLATION_PROVENANCE_CONFIRMED",
        )
    return _command(
        connection,actor,command,"goal.task.cancel.provenance.confirm.v1",apply,
    )


def report_task_outcome(connection: Connection, actor: TrustedActor,
                        command: ReportTaskOutcomeCommand) -> TaskCommandResult:
    def apply(cur,receipt):
        # All evidence-driven readiness changes serialize with confirmations,
        # graph updates and corrections within this selected persona.
        _graph_lock(cur,actor,command.instance_id)
        task=_task(cur,actor,command.instance_id,command.task_id)
        if task["version"]!=command.expected_task_version:
            raise VersionConflict("task changed")
        if task["status"] in ("CANCELLED","USER_CONFIRMED","AGENT_VERIFIED"):
            raise VersionConflict("terminal task cannot accept progress")
        # Reporting DONE is evidence, not VERIFIED task completion.
        status="USER_REPORTED_DONE" if command.report=="DONE" else "PLANNED"
        report_id=uuid4()
        event=_publish(cur,actor,command.instance_id,"goal.task.outcome.reported.v1",{
            "task_id":str(command.task_id),"report":command.report,
            "report_id":str(report_id),
            "epistemic_status":"USER_REPORTED","classification_status":"UNREVIEWED",
            "approval_turn_id":str(command.approval_turn_id),
        },receipt)
        cur.execute(
            """INSERT INTO task_outcome_reports(
                 report_id,task_id,goal_id,user_id,instance_id,report,
                 source_conversation_id,source_turn_id,source_quote,
                 approval_turn_id,event_id
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (report_id,task["task_id"],task["goal_id"],actor.user_id,
             command.instance_id,command.report,command.conversation_id,
             command.evidence_turn_id,command.evidence_quote,
             command.approval_turn_id,event),
        )
        cur.execute(
            """UPDATE goal_tasks SET status=%s,version=version+1,
                 updated_at=clock_timestamp() WHERE task_id=%s RETURNING version""",
            (status,command.task_id),
        )
        return TaskCommandResult(task_id=command.task_id,
                                 version=cur.fetchone()["version"],
                                 event_id=event,action="OUTCOME_REPORTED",
                                 report_id=report_id)
    return _command(connection,actor,command,"goal.task.outcome.report.v1",apply)


def confirm_user_task(connection: Connection, actor: TrustedActor,
                      command: ConfirmUserTaskCommand) -> TaskCommandResult:
    """Convert a reported action into explicit USER_CONFIRMED, never VERIFIED.

    A separate action-bound user confirmation permits dependent USER work to
    proceed. AGENT tasks need a future operation-result verification gate.
    Goal/ancestor statuses are SHARE-locked through commit (Codex #19 race).
    """
    def apply(cur,receipt):
        _graph_lock(cur,actor,command.instance_id)
        task=_task(cur,actor,command.instance_id,command.task_id)
        if task["version"]!=command.expected_task_version:
            raise VersionConflict("task changed")
        if task["executor"]!="USER" or task["evidence_policy"]!="USER_CONFIRMATION":
            raise PermissionDenied("only user-executed work accepts user confirmation")
        if task["status"]!="USER_REPORTED_DONE":
            raise VersionConflict("user completion needs an outstanding DONE report")
        cur.execute(
            """SELECT report_id FROM task_outcome_reports
               WHERE report_id=%s AND task_id=%s AND goal_id=%s
                 AND user_id=%s AND instance_id=%s AND report='DONE'""",
            (command.report_id,command.task_id,task["goal_id"],
             actor.user_id,command.instance_id),
        )
        if cur.fetchone() is None:
            raise PermissionDenied("task report does not belong to this action")
        latest=_latest_report(cur,actor,command.instance_id,command.task_id)
        if (latest is None or latest["report_id"]!=command.report_id
            or latest["report"]!="DONE"):
            raise VersionConflict("DONE report was superseded by newer task evidence")
        if not latest["source_current"]:
            raise VersionConflict("DONE report source evidence requires reassessment")
        _active_goal_chain(cur,actor,command.instance_id,task["goal_id"])
        if task["suspended"]:
            raise VersionConflict("user-suspended task cannot be confirmed actionable")
        cur.execute(
            """SELECT 1 FROM goal_tasks WHERE user_id=%s AND instance_id=%s
                 AND exclusive_only AND task_id<>%s LIMIT 1""",
            (actor.user_id,command.instance_id,command.task_id),
        )
        if cur.fetchone() is not None:
            raise VersionConflict("another task has exclusive priority")
        # A prerequisite can be historically USER_CONFIRMED but no longer
        # effective after a correction further up the DAG. Check the complete
        # dependency closure, not only immediate predecessor status.
        unmet,effective,predecessors,current=_confirmation_state(
            cur,actor,command.instance_id,[command.task_id],
        )
        if unmet.get(command.task_id):
            raise VersionConflict("prerequisite confirmation is no longer effective")
        for predecessor in predecessors.get(command.task_id,()):
            if not effective.get(predecessor) or predecessor not in current:
                raise VersionConflict("prerequisite is not effectively confirmed")
        version=task["version"]+1
        confirmation_id=uuid4()
        event=_publish(cur,actor,command.instance_id,"goal.task.user_confirmed.v1",{
            "task_id":str(command.task_id),"report_id":str(command.report_id),
            "confirmation_id":str(confirmation_id),
            "epistemic_status":"USER_CONFIRMED","independently_verified":False,
            "approval_turn_id":str(command.approval_turn_id),
            "task_version":version,
        },receipt)
        cur.execute(
            """INSERT INTO task_user_confirmations(
                 confirmation_id,report_id,task_id,goal_id,user_id,instance_id,
                 task_version,source_conversation_id,source_turn_id,
                 approval_turn_id,source_quote,event_id
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (confirmation_id,command.report_id,command.task_id,task["goal_id"],
             actor.user_id,command.instance_id,version,command.conversation_id,
             command.evidence_turn_id,command.approval_turn_id,
             command.evidence_quote,event),
        )
        for predecessor in sorted(predecessors.get(command.task_id,()),key=str):
            cur.execute(
                """INSERT INTO task_confirmation_prerequisites(
                     confirmation_id,task_id,prerequisite_task_id,
                     prerequisite_confirmation_id,user_id,instance_id
                   ) VALUES(%s,%s,%s,%s,%s,%s)""",
                (confirmation_id,command.task_id,predecessor,
                 current[predecessor],actor.user_id,command.instance_id),
            )
        cur.execute(
            """UPDATE goal_tasks SET status='USER_CONFIRMED',exclusive_only=false,
                 version=%s,updated_at=clock_timestamp()
               WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
            (version,command.task_id,actor.user_id,command.instance_id),
        )
        return TaskCommandResult(task_id=command.task_id,version=version,
                                 event_id=event,action="USER_COMPLETION_CONFIRMED",
                                 report_id=command.report_id,
                                 confirmation_id=confirmation_id)
    return _command(connection,actor,command,"goal.task.user.confirm.v1",apply)


def correct_task_outcome(connection: Connection, actor: TrustedActor,
                         command: CorrectTaskOutcomeCommand) -> TaskCommandResult:
    """Record a correction and move only this task into NEEDS_REVIEW.

    Earlier reports/confirmations remain immutable. Downstream task evidence
    is not silently rewritten: read/confirmation admission computes effective
    prerequisite validity transitively. Corrections remain admissible even
    when the associated goal is paused or the task was user-suspended.
    """
    def apply(cur,receipt):
        _graph_lock(cur,actor,command.instance_id)
        task=_task(cur,actor,command.instance_id,command.task_id)
        if task["version"]!=command.expected_task_version:
            raise VersionConflict("task changed before its correction")
        if task["status"] in ("CANCELLED","NEEDS_REVIEW"):
            raise VersionConflict("task has no current completion claim to correct")

        if command.superseded_report_id is not None:
            if task["status"] not in ("PLANNED","USER_REPORTED_DONE"):
                raise VersionConflict("confirmed task must correct its confirmation")
            cur.execute(
                """SELECT 1 FROM task_outcome_reports
                   WHERE report_id=%s AND task_id=%s AND goal_id=%s
                     AND user_id=%s AND instance_id=%s""",
                (command.superseded_report_id,command.task_id,task["goal_id"],
                 actor.user_id,command.instance_id),
            )
            if cur.fetchone() is None:
                raise PermissionDenied("report not owned by this task")
            latest=_latest_report(cur,actor,command.instance_id,command.task_id)
            if latest is None or latest["report_id"]!=command.superseded_report_id:
                raise VersionConflict("report already superseded by newer evidence")
        else:
            if task["status"]!="USER_CONFIRMED":
                raise VersionConflict("task has no effective user confirmation")
            cur.execute(
                """SELECT confirmation_id FROM task_user_confirmations
                   WHERE task_id=%s AND user_id=%s AND instance_id=%s
                   ORDER BY task_version DESC LIMIT 1""",
                (command.task_id,actor.user_id,command.instance_id),
            )
            latest=cur.fetchone()
            if (latest is None or
                latest["confirmation_id"]!=command.superseded_confirmation_id):
                raise VersionConflict("confirmation is not the latest effective one")

        correction_id=uuid4()
        version=task["version"]+1
        event=_publish(cur,actor,command.instance_id,"goal.task.outcome.corrected.v1",{
            "task_id":str(command.task_id),"correction_id":str(correction_id),
            "superseded_report_id":(
                str(command.superseded_report_id)
                if command.superseded_report_id else None),
            "superseded_confirmation_id":(
                str(command.superseded_confirmation_id)
                if command.superseded_confirmation_id else None),
            "old_status":task["status"],"new_status":"NEEDS_REVIEW",
            "reason":command.reason.strip(),"task_version":version,
            "source_turn_id":str(command.evidence_turn_id),
            "approval_turn_id":str(command.approval_turn_id),
        },receipt)
        cur.execute(
            """INSERT INTO task_outcome_corrections(
                 correction_id,task_id,goal_id,user_id,instance_id,task_version,
                 superseded_report_id,superseded_confirmation_id,
                 old_status,reason,source_conversation_id,source_turn_id,
                 source_quote,approval_turn_id,event_id
               ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (correction_id,command.task_id,task["goal_id"],actor.user_id,
             command.instance_id,version,command.superseded_report_id,
             command.superseded_confirmation_id,task["status"],
             command.reason.strip(),command.conversation_id,
             command.evidence_turn_id,command.evidence_quote,
             command.approval_turn_id,event),
        )
        cur.execute(
            """UPDATE goal_tasks SET status='NEEDS_REVIEW',version=%s,
                 updated_at=clock_timestamp()
               WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
            (version,command.task_id,actor.user_id,command.instance_id),
        )
        return TaskCommandResult(task_id=command.task_id,version=version,
                                 event_id=event,action="OUTCOME_CORRECTED",
                                 correction_id=correction_id)
    return _command(connection,actor,command,"goal.task.outcome.correct.v1",apply)


def reopen_verified_agent_task(connection: Connection, actor: TrustedActor,
                               command: ReopenVerifiedAgentTaskCommand) -> TaskCommandResult:
    """Explicit user correction and replan, not retry or operation admission."""
    def apply(cur,receipt):
        _graph_lock(cur,actor,command.instance_id)
        task=_task(cur,actor,command.instance_id,command.task_id)
        if task["version"]!=command.expected_task_version or task["status"]!="AGENT_VERIFIED":
            raise VersionConflict("verified task changed before reopening")
        cur.execute(
            """SELECT 1 FROM task_completion_identities WHERE completion_id=%s
               AND task_id=%s AND user_id=%s AND instance_id=%s AND task_version=%s
               AND kind='AGENT_VERIFIED'""",
            (command.completion_id,command.task_id,actor.user_id,command.instance_id,task["version"]),
        )
        if cur.fetchone() is None:
            raise VersionConflict("reopening must cite the exact current completion")
        # A correction remains available for an inactive goal. PLANNED is
        # not actionable under an inactive ancestry and grants no operation.
        version=task["version"]+1
        correction_id=uuid4()
        event=_publish(cur,actor,command.instance_id,"goal.task.agent_completion_reopened.v1",{
            "task_id":str(command.task_id),"completion_id":str(command.completion_id),
            "correction_id":str(correction_id),"task_version":version,
            "old_status":"AGENT_VERIFIED","new_status":"PLANNED",
            "source_turn_id":str(command.evidence_turn_id),
            "approval_turn_id":str(command.approval_turn_id),"reason":command.reason.strip(),
            "dispatch_authorized":False,
        },receipt)
        cur.execute(
            """INSERT INTO task_agent_completion_reopenings(
                 correction_id,completion_id,task_id,user_id,instance_id,task_version,
                 reason,source_conversation_id,source_turn_id,approval_turn_id,event_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (correction_id,command.completion_id,command.task_id,actor.user_id,
             command.instance_id,version,command.reason.strip(),command.conversation_id,
             command.evidence_turn_id,command.approval_turn_id,event),
        )
        cur.execute(
            """UPDATE goal_tasks SET status='PLANNED',version=%s,updated_at=clock_timestamp()
               WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
            (version,command.task_id,actor.user_id,command.instance_id),
        )
        return TaskCommandResult(task_id=command.task_id,version=version,event_id=event,
                                 action="AGENT_COMPLETION_REOPENED",correction_id=correction_id)
    return _command(connection,actor,command,"goal.task.agent_completion.reopen.v1",apply)


def set_task_priority(connection: Connection, actor: TrustedActor,
                      command: SetTaskPriorityCommand) -> TaskCommandResult:
    """Version, enforce and record separate durable user priority constraints."""
    def apply(cur,receipt):
        _graph_lock(cur,actor,command.instance_id)
        task=_task(cur,actor,command.instance_id,command.task_id)
        if task["version"]!=command.expected_task_version:
            raise VersionConflict("task changed")
        if task["status"] in ("CANCELLED","USER_CONFIRMED","AGENT_VERIFIED"):
            raise VersionConflict("terminal task cannot be prioritized")
        changes={}
        if command.rule in ("PREFER_OVER","RUN_AFTER"):
            other=_task(cur,actor,command.instance_id,command.other_task_id,lock="SHARE")
            if other["status"]=="CANCELLED":
                raise VersionConflict("cancelled task is not a valid priority target")
            if command.rule=="RUN_AFTER":
                if _would_cycle(cur,actor,command.instance_id,
                                command.task_id,command.other_task_id):
                    raise VersionConflict("RUN_AFTER would introduce a cycle")
                changes["run_after_task_id"]=command.other_task_id
            else:
                changes["preferred_over_task_id"]=command.other_task_id
        elif command.rule=="CLEAR_PREFERENCE":
            changes["preferred_over_task_id"]=None
        elif command.rule=="CLEAR_RUN_AFTER":
            changes["run_after_task_id"]=None
        elif command.rule in ("SUSPEND","RESUME"):
            changes["suspended"]=command.rule=="SUSPEND"
        elif command.rule in ("ONLY","CLEAR_ONLY"):
            changes["exclusive_only"]=command.rule=="ONLY"
            if command.rule=="ONLY":
                _require_goal_not_achieved(cur,actor,command.instance_id,command.task_id)
                cur.execute(
                    """SELECT 1 FROM goal_tasks
                       WHERE user_id=%s AND instance_id=%s
                         AND exclusive_only AND task_id<>%s LIMIT 1""",
                    (actor.user_id,command.instance_id,command.task_id),
                )
                if cur.fetchone() is not None:
                    raise VersionConflict("another task already has exclusive priority")
        elif command.rule=="SET_DEADLINE":
            if command.deadline<=datetime.now(timezone.utc):
                raise VersionConflict("task deadline must be in the future")
            changes["deadline"]=command.deadline
        elif command.rule=="CLEAR_DEADLINE":
            changes["deadline"]=None
        else:
            raise ValueError("unsupported task priority rule")
        if all(task[key]==value for key,value in changes.items()):
            raise VersionConflict("priority would not change task state")
        event=_publish(cur,actor,command.instance_id,"goal.task.priority.set.v1",{
            "task_id":str(command.task_id),"rule":command.rule,
            "other_task_id":str(command.other_task_id) if command.other_task_id else None,
            "deadline":command.deadline.isoformat() if command.deadline else None,
            "approval_turn_id":str(command.approval_turn_id),
        },receipt)
        version=task["version"]+1
        setters=",".join(f"{key}=%s" for key in changes)
        cur.execute(
            f"""UPDATE goal_tasks SET {setters},version=%s,
                 updated_at=clock_timestamp()
               WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
            (*changes.values(),version,command.task_id,
             actor.user_id,command.instance_id),
        )
        cur.execute(
            """INSERT INTO task_priority_rules(
                 priority_id,task_id,goal_id,user_id,instance_id,rule,
                 other_task_id,deadline,task_version,
                 source_conversation_id,source_turn_id,source_quote,
                 approval_turn_id,event_id
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (uuid4(),task["task_id"],task["goal_id"],actor.user_id,
             command.instance_id,command.rule,command.other_task_id,
             command.deadline,version,command.conversation_id,
             command.evidence_turn_id,command.evidence_quote,
             command.approval_turn_id,event),
        )
        return TaskCommandResult(task_id=command.task_id,
                                 version=version,event_id=event,action="PRIORITY_SET")
    return _command(connection,actor,command,"goal.task.priority.set.v1",apply)


def list_tasks(connection: Connection, actor: TrustedActor, instance_id: UUID,
               goal_id: UUID, *, limit: int=64) -> tuple[TaskView,...]:
    """Derive scoped planning readiness, never imply task operation authority."""
    require_idle(connection)
    _require_actor(actor)
    if not 1<=limit<=MAX_TASKS_PER_GOAL:
        raise ValueError("invalid task list limit")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _read_selected(cur,actor,instance_id)
            _graph_read_lock(cur,actor,instance_id)
            from .goal_dependency_readiness import lock_dependency_reads,dependency_blocker
            lineages,contexts=lock_dependency_reads(cur,actor,instance_id,[goal_id])
            active=all(row["status"]=="ACTIVE" for row in lineages[goal_id])
            lock_scope(cur,actor.user_id,instance_id)
            dependency=dependency_blocker(cur,actor,contexts[0])
            now=_task_clock(cur)
            return _project_task_views(cur,actor,instance_id,goal_id,
                                       active=active,dependency=dependency,now=now,limit=limit)


def _project_task_views(cur,actor,instance_id,goal_id,*,active,dependency,now,limit,planning=False):
    """Task-owned projection under caller's existing graph/Goal/evidence fences.

    Planning requests all noncancelled ordinary and current-window Tasks,
    with one sentinel row beyond its remaining budget. Never approve a
    truncated plan; public list_tasks retains its usual history pagination.
    This performs no new locks or dispatch checks.
    """
    now=now.astimezone(timezone.utc)
    # Current occurrences must not be hidden behind retained history.
    # Ordinary tasks keep their original order.
    cur.execute(
        """SELECT t.*,s.window_start AS recurring_start,s.window_end AS recurring_end,
                  s.window_start_at AS recurring_start_at,s.window_end_at AS recurring_end_at,
                  s.calendar_timezone AS recurring_calendar_timezone,
                  workflow_task_plan_current(t.user_id,t.instance_id,t.task_id) AS plan_current
           FROM goal_tasks t LEFT JOIN goal_recurring_task_slots s
             ON s.task_id=t.task_id AND s.goal_id=t.goal_id
             AND s.user_id=t.user_id AND s.instance_id=t.instance_id
           WHERE t.goal_id=%s AND t.user_id=%s AND t.instance_id=%s
             AND (NOT %s OR (
                 t.status<>'CANCELLED' AND (s.task_id IS NULL OR (
                   COALESCE(s.window_start_at,s.window_start::timestamp AT TIME ZONE 'UTC')<=%s
                   AND COALESCE(s.window_end_at,s.window_end::timestamp AT TIME ZONE 'UTC')>%s))))
           ORDER BY CASE
               WHEN s.task_id IS NULL THEN 1
               WHEN COALESCE(s.window_start_at,s.window_start::timestamp AT TIME ZONE 'UTC')<=%s
                AND COALESCE(s.window_end_at,s.window_end::timestamp AT TIME ZONE 'UTC')>%s THEN 0
               ELSE 2 END,
               s.window_start DESC NULLS LAST,t.created_at,t.task_id
           LIMIT %s""",
        (goal_id,actor.user_id,instance_id,planning,now,now,now,now,limit),
    )
    rows=cur.fetchall()
    if planning and len(rows)>=limit:
        raise VersionConflict("Goal planning Task review budget exceeded; review a smaller branch")
    ids=[row["task_id"] for row in rows]
    if not ids:
        return ()
    cur.execute(
        """SELECT task_id,prerequisite_task_id FROM task_dependencies
           WHERE task_id=ANY(%s) AND user_id=%s AND instance_id=%s""",
        (ids,actor.user_id,instance_id),
    )
    edges={}
    for row in cur.fetchall():
        edges.setdefault(row["task_id"],set()).add(row["prerequisite_task_id"])
    # Check the complete prerequisite closure (including RUN_AFTER),
    # so a corrected ancestor invalidates downstream readiness even
    # when intermediate tasks remain historically USER_CONFIRMED.
    unmet_by_task,effective_by_task,_,completion_ids=_confirmation_state(
        cur,actor,instance_id,ids,
    )
    cur.execute(
        """SELECT task_id FROM goal_tasks
           WHERE user_id=%s AND instance_id=%s AND exclusive_only""",
        (actor.user_id,instance_id),
    )
    only=cur.fetchone()
    only_id=only["task_id"] if only else None
    result=[]
    for task in rows:
        blockers=[]
        if task["status"]=="CANCELLED":
            blockers.append("CANCELLED")
        elif task["status"] in ("USER_CONFIRMED","AGENT_VERIFIED"):
            blockers.append(task["status"])
        elif task["status"]=="USER_REPORTED_DONE":
            blockers.append("AWAITING_USER_CONFIRMATION")
        elif task["status"]=="NEEDS_REVIEW":
            blockers.append("NEEDS_REVIEW")
        report_stale=False
        if task["status"]=="USER_REPORTED_DONE":
            report=_latest_report(cur,actor,instance_id,task["task_id"])
            report_stale=report is None or not report["source_current"]
        if task["status"]!="CANCELLED" and (not task["plan_current"] or report_stale):
            blockers.append("SOURCE_EVIDENCE_REQUIRES_REASSESSMENT")
        if not active:
            blockers.append("GOAL_OR_ANCESTOR_INACTIVE")
        # A planning constraint does not retroactively revoke a
        # completed Task or its independent outcome evidence.
        if task["status"]=="PLANNED" and dependency is not None:
            blockers.append("GOAL_PREREQUISITE_REQUIRES_REASSESSMENT"
                if dependency.state=="REASSESSMENT_REQUIRED"
                else "GOAL_PREREQUISITE_UNFINISHED")
        if task["suspended"]:
            blockers.append("USER_SUSPENDED")
        if only_id is not None and only_id!=task["task_id"]:
            blockers.append("EXCLUSIVE_OTHER")
        unmet=unmet_by_task.get(task["task_id"],())
        if unmet:
            blockers.append("PREREQUISITE_NOT_CONFIRMED")
        if task["status"] in ("USER_CONFIRMED","AGENT_VERIFIED") and not effective_by_task.get(task["task_id"],False):
            blockers.append("CONFIRMATION_REQUIRES_REASSESSMENT")
        if task["deadline"] is not None and task["deadline"]<=now:
            blockers.append("DEADLINE_EXPIRED")
        if (task["recurring_start"] is not None and not (
                task["recurring_start_at"]<=now<task["recurring_end_at"]
                if task["recurring_start_at"] is not None
                else task["recurring_start"]<=now.date()<task["recurring_end"])):
            blockers.append("RECURRING_WINDOW_CLOSED")
        if task["executor"]=="AGENT" and task["status"]!="AGENT_VERIFIED":
            blockers.append("CAPABILITY_AND_PERMISSION_UNCHECKED")
        result.append(TaskView(
            task_id=task["task_id"],goal_id=goal_id,title=task["title"],
            action_description=task["action_description"],
            executor=task["executor"],evidence_policy=task["evidence_policy"],
            completion_criterion=task["completion_criterion"],
            evidence_requirement=task["evidence_requirement"],
            capability=task["capability"],status=task["status"],
            version=task["version"],actionable=not blockers,
            blockers=tuple(blockers),
            prerequisite_ids=tuple(sorted(edges.get(task["task_id"],()),key=str)),
            preferred_over=(task["preferred_over_task_id"],)
                if task["preferred_over_task_id"] else (),
            run_after=(task["run_after_task_id"],)
                if task["run_after_task_id"] else (),
            deadline=task["deadline"],
            exclusive_only=task["exclusive_only"],
            recurring_window=(TaskRecurringWindow(
                start_at=task["recurring_start_at"] or datetime.combine(
                    task["recurring_start"],datetime.min.time(),tzinfo=timezone.utc),
                end_at=task["recurring_end_at"] or datetime.combine(
                    task["recurring_end"],datetime.min.time(),tzinfo=timezone.utc),
                calendar_timezone=task["recurring_calendar_timezone"] or "UTC")
                if task["recurring_start"] is not None else None),
            unmet_dependencies=unmet,
            effective_completion=effective_by_task.get(
                task["task_id"],False,
            ),
            completion_id=completion_ids.get(task["task_id"])
                if task["status"] in ("USER_CONFIRMED","AGENT_VERIFIED") else None,
            independently_verified=(task["status"]=="AGENT_VERIFIED"
                and effective_by_task.get(task["task_id"],False)),
            needs_reassessment=(
                task["status"]=="NEEDS_REVIEW"
                or (task["status"]!="CANCELLED" and (not task["plan_current"] or report_stale))
                or (task["status"] in ("USER_CONFIRMED","AGENT_VERIFIED")
                    and not effective_by_task.get(task["task_id"],False))
            ),
        ))
    return tuple(result)
