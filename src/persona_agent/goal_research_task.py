"""Bounded Goal-derived research Task admission, no autonomous disclosure.

Task creation is independently approved through the existing Task owner.
Only the registered Crossref plan shape is admitted. No ProcedureRun is
fabricated for a provider lookup; result acceptance remains separate.
"""
from .external_research_contracts import RESEARCH_OPERATION
from .goal_contracts import ResearchGoalTaskCommand
from .task_contracts import CreateTaskCommand
from .task_state import _graph_read_lock,_task
from .goal_dependency_readiness import lock_dependency_reads,require_dependency_admission
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import require_current

TITLE="Discover external strategy references"
CRITERION="Retrieve at least one current Crossref bibliographic reference for the approved query."
EVIDENCE="Exact completed research attempt with current source and approval; metadata only."


def task_action(query):
    return "Discover Crossref bibliographic references for: "+query


def research_task_plan(*,instance_id,expected_generation,idempotency_key,conversation_id,
                       evidence_turn_id,evidence_quote,task_id,goal_id,expected_goal_version,query):
    """Build an inert plan for the Goal; caller obtains exact Task approval.

    Query validation is the same as the existing external research contract.
    This function never calls a model, creates a Task or discloses a query.
    """
    from .goal_contracts import ResearchGoalStrategiesCommand
    fields=dict(instance_id=instance_id,expected_generation=expected_generation,
        idempotency_key=idempotency_key,conversation_id=conversation_id,
        evidence_turn_id=evidence_turn_id,evidence_quote=evidence_quote,
        goal_id=goal_id,expected_goal_version=expected_goal_version)
    checked=ResearchGoalStrategiesCommand(**fields,query=query)
    if checked.query!=checked.query.strip():
        raise ValueError("research Task query must not have surrounding whitespace")
    return CreateTaskCommand(**fields,task_id=task_id,title=TITLE,
        action_description=task_action(checked.query),completion_criterion=CRITERION,
        evidence_requirement=EVIDENCE,executor="AGENT",capability=RESEARCH_OPERATION)


def lock_research_task(cur,actor,instance_id,goal_id,task_id,version,query,*,staging=False):
    # Existing operation -> graph -> Task -> sorted Goal union -> Memory
    # order. Never acquire a new owner lock after the evidence fence.
    _graph_read_lock(cur,actor,instance_id)
    task=_task(cur,actor,instance_id,task_id,lock="UPDATE" if staging else "SHARE")
    if staging:
        cur.execute("SELECT 1 FROM goal_research_task_grants WHERE task_id=%s",(task_id,))
        if cur.fetchone() is not None:
            raise VersionConflict("research Task already has a staged attempt")
    if (task["goal_id"]!=goal_id or task["executor"]!="AGENT"
            or task["evidence_policy"]!="OPERATION_RESULT" or task["capability"]!=RESEARCH_OPERATION
            or task["title"]!=TITLE or task["action_description"]!=task_action(query)
            or task["completion_criterion"]!=CRITERION or task["evidence_requirement"]!=EVIDENCE):
        raise PermissionDenied("research Task does not match the approved Goal and exact query")
    if (task["version"]!=version or task["status"]!="PLANNED" or task["suspended"]
            or task["deadline"] is not None or task["run_after_task_id"] is not None
            or task["exclusive_only"] or task["preferred_over_task_id"] is not None):
        raise VersionConflict("research Task changed or has unsupported scheduling constraints")
    # This first slice intentionally does not qualify prerequisite Task
    # evidence or arbitrate contested Task priority. Fail closed, not bypass.
    cur.execute(
        """SELECT EXISTS(SELECT 1 FROM task_dependencies WHERE task_id=%s AND user_id=%s AND instance_id=%s)
             OR EXISTS(SELECT 1 FROM goal_tasks WHERE user_id=%s AND instance_id=%s
                        AND exclusive_only AND task_id<>%s) AS blocked""",
        (task_id,actor.user_id,instance_id,actor.user_id,instance_id,task_id))
    if cur.fetchone()["blocked"]:
        raise VersionConflict("research Task prerequisites or exclusive work require review")
    lineages,contexts=lock_dependency_reads(cur,actor,instance_id,[goal_id])
    return task,lineages[goal_id],contexts


def require_task_evidence(cur,actor,instance_id,stage):
    task,_,contexts=stage
    require_current(cur,actor.user_id,instance_id,"task_plan",task["task_id"])
    for context in contexts:
        require_dependency_admission(cur,actor,context)


def request_goal_research_task(connection,actor,command:ResearchGoalTaskCommand):
    """Stage exact user-approved disclosure, then use the existing P0 queue."""
    if type(command) is not ResearchGoalTaskCommand:
        raise TypeError("validated Goal research Task command required")
    from .external_research import request_external_research
    return request_external_research(connection,actor,command)
