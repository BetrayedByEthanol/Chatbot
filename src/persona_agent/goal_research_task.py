"""Bounded Goal-derived research Task admission, no autonomous disclosure.

Task creation is independently approved through the existing Task owner.
Only the registered Crossref plan shape is admitted. No ProcedureRun is
fabricated for a provider lookup; result acceptance remains separate.
"""
from .external_research_contracts import RESEARCH_OPERATION,RESEARCH_TASK_CRITERION
from .goal_contracts import ResearchGoalTaskCommand
from .task_contracts import CreateTaskCommand
from .task_state import _graph_read_lock,_task
from .goal_dependency_readiness import lock_dependency_reads,require_dependency_admission
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import require_current

TITLE="Discover external strategy references"
CRITERION=RESEARCH_TASK_CRITERION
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


def matches_research_plan(task,goal_id,query):
    return (task["goal_id"]==goal_id and task["executor"]=="AGENT"
            and task["evidence_policy"]=="OPERATION_RESULT" and task["capability"]==RESEARCH_OPERATION
            and task["title"]==TITLE and task["action_description"]==task_action(query)
            and task["completion_criterion"]==CRITERION and task["evidence_requirement"]==EVIDENCE)


def lock_research_task(cur,actor,instance_id,goal_id,task_id,version,query,*,staging=False,completing=False):
    # Existing operation -> graph -> Task -> sorted Goal union -> Memory
    # order. Never acquire a new owner lock after the evidence fence.
    _graph_read_lock(cur,actor,instance_id)
    task=_task(cur,actor,instance_id,task_id,lock="UPDATE" if staging or completing else "SHARE")
    if staging:
        cur.execute(
            """SELECT g.research_id,g.task_version,c.completion_id,x.task_version AS reopened_version
               FROM goal_research_task_grants g
               LEFT JOIN task_research_completions c ON c.operation_id=g.research_id
                 AND c.task_id=g.task_id AND c.user_id=g.user_id AND c.instance_id=g.instance_id
               LEFT JOIN task_agent_completion_reopenings x ON x.completion_id=c.completion_id
                 AND x.task_id=c.task_id AND x.user_id=c.user_id AND x.instance_id=c.instance_id
               WHERE g.task_id=%s AND g.user_id=%s AND g.instance_id=%s
               ORDER BY g.task_version DESC LIMIT 1""",(task_id,actor.user_id,instance_id))
        prior=cur.fetchone()
        # A failed or empty lookup does not silently become retryable.
        # Only the exact latest verified completion explicitly reopened
        # at the current version permits a new separately approved grant.
        if prior is not None and (prior["reopened_version"]!=version or prior["task_version"]>=version):
            raise VersionConflict("research Task already has a staged attempt; a fresh reopened version is required")
    if not matches_research_plan(task,goal_id,query):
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
    cur.execute("SELECT research_task_reopened_version_current(%s,%s,%s,%s) AS eligible",
                (actor.user_id,instance_id,task["task_id"],task["version"]))
    if not cur.fetchone()["eligible"]:
        raise VersionConflict("research Task reopening source requires reassessment")
    for context in contexts:
        require_dependency_admission(cur,actor,context)


def request_goal_research_task(connection,actor,command:ResearchGoalTaskCommand):
    """Stage exact user-approved disclosure, then use the existing P0 queue."""
    if type(command) is not ResearchGoalTaskCommand:
        raise TypeError("validated Goal research Task command required")
    from .external_research import request_external_research
    return request_external_research(connection,actor,command)
