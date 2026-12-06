"""Task-owner qualification and durable acceptance of a registered lookup.

No provider, model, arbitrary computation, or ProcedureRun is involved.
Read qualification is a bounded point-in-time proof; commit revalidates it.
"""
from uuid import uuid4

from .external_research_contracts import RESEARCH_OPERATION,digest
from .goal_research_task import matches_research_plan,lock_research_task,require_task_evidence
from .external_research import _result
from .goal_outcome import _goal_source_current
from .goal_state import _publish
from .task_state import _graph_lock,_confirmation_state
from .task_outcome_contracts import AgentTaskOutcomeAssessment,ResearchTaskEvidencePin,AgentTaskCompletionResult
from .runtime import VersionConflict
from .workflow_evidence import lock_scope


def qualify_research(cur,actor,command,task,op,selected):
    uid,iid=actor.user_id,command.instance_id
    base=dict(task_id=command.task_id,operation_id=command.operation_id)
    def unknown(reason):
        return AgentTaskOutcomeAssessment(**base,disposition="UNKNOWN",reason=reason)
    if (task["executor"]!="AGENT" or task["capability"]!=RESEARCH_OPERATION
            or task["status"]!="PLANNED" or op["operation_type"]!=RESEARCH_OPERATION
            or op["effect_class"]!="READ_ONLY"):
        return unknown("UNSUPPORTED_TASK")
    if task["completion_criterion"]!=command.criterion.render():
        return unknown("UNSUPPORTED_CRITERION")
    if op["status"]!="COMPLETED" or op["effect_status"]!="CONFIRMED":
        return unknown("OPERATION_NOT_COMPLETED")
    cur.execute(
        """SELECT g.*,j.query,j.selection_generation FROM goal_research_task_grants g
           JOIN external_strategy_research j ON j.research_id=g.research_id AND j.goal_id=g.goal_id
             AND j.user_id=g.user_id AND j.instance_id=g.instance_id
           WHERE g.research_id=%s AND g.task_id=%s AND g.user_id=%s AND g.instance_id=%s""",
        (command.operation_id,command.task_id,uid,iid))
    grant=cur.fetchone()
    if grant is None:
        return unknown("RESULT_NOT_CURRENT")
    if (grant["query"]!=command.criterion.query
            or not matches_research_plan(task,grant["goal_id"],grant["query"])):
        return unknown("INPUT_NOT_APPROVED")
    if (grant["task_version"]!=task["version"] or task["suspended"]
            or op["input_versions"]!={"task":task["version"]}
            or op["selection_generation"]!=grant["selection_generation"]
            or selected["generation"]!=grant["selection_generation"]):
        return unknown("RESULT_NOT_CURRENT")
    if (task["run_after_task_id"] is not None or task["deadline"] is not None
            or task["exclusive_only"] or task["preferred_over_task_id"] is not None):
        return unknown("PREREQUISITES_CHANGED")
    cur.execute(
        """SELECT EXISTS(SELECT 1 FROM task_dependencies WHERE task_id=%s AND user_id=%s AND instance_id=%s)
             OR EXISTS(SELECT 1 FROM goal_tasks WHERE user_id=%s AND instance_id=%s
                        AND exclusive_only AND task_id<>%s) AS blocked""",
        (command.task_id,uid,iid,uid,iid,command.task_id))
    if cur.fetchone()["blocked"]:
        return unknown("PREREQUISITES_CHANGED")
    result,references=_result(cur,uid,iid,command.operation_id,op["claim_generation"])
    if result is None:
        return unknown("SOURCE_STALE")
    cur.execute("SELECT revision FROM historical_recall_revisions WHERE user_id=%s AND instance_id=%s",(uid,iid))
    memory=cur.fetchone()
    if memory is None:
        return unknown("SOURCE_STALE")
    proof=ResearchTaskEvidencePin(goal_id=task["goal_id"],task_version=task["version"],
        operation_version=op["version"],claim_generation=op["claim_generation"],
        selection_generation=selected["generation"],memory_revision=memory["revision"],
        criterion_sha256=digest(command.criterion.render()),result_sha256=result["content_sha256"],
        query_sha256=digest(grant["query"]),reference_count=len(references))
    return AgentTaskOutcomeAssessment(**base,disposition="MATCHED" if references else "MISMATCH",
        reason="CRITERION_MATCHED" if references else "OUTPUT_MISMATCH",proof=proof)


def accept_research(cur,actor,command,proof,selected,receipt):
    uid,iid=actor.user_id,command.instance_id
    # Terminal operation has no further execution transition. Read it
    # without taking the P0 operation lock in reverse graph lock order.
    _graph_lock(cur,actor,iid)
    stage=lock_research_task(cur,actor,iid,proof.goal_id,command.task_id,
        command.expected_task_version,command.criterion.query,completing=True)
    task,lineage,_=stage
    if any(g["status"]!="ACTIVE" or g["creation_authority"]!="USER_APPROVED" for g in lineage):
        raise VersionConflict("research Task Goal or ancestry no longer active")
    cur.execute(
        "SELECT * FROM operations WHERE operation_id=%s AND user_id=%s AND instance_id=%s AND task_id=%s",
        (command.operation_id,uid,iid,command.task_id))
    op=cur.fetchone()
    if op is None:
        raise VersionConflict("research Task result binding changed")
    current=qualify_research(cur,actor,command,task,op,selected)
    if current.disposition!="MATCHED" or current.proof!=proof:
        raise VersionConflict("research Task completion proof changed")
    completion_id=uuid4()
    version=task["version"]+1
    event=_publish(cur,actor,iid,"goal.task.agent_verified.v1",{
        "task_id":str(command.task_id),"completion_id":str(completion_id),
        "operation_id":str(command.operation_id),"task_version":version,
        "claim_generation":proof.claim_generation,"criterion_kind":"CROSSREF_REFERENCES_V1",
        "criterion_sha256":proof.criterion_sha256,"result_sha256":proof.result_sha256,
        "query_sha256":proof.query_sha256,"reference_count":proof.reference_count,
        "epistemic_status":"AGENT_VERIFIED","dispatch_authorized":False,
        "goal_completion_changed":False,"strategy_effectiveness_verified":False,
    },receipt)
    cur.execute(
        """INSERT INTO task_research_completions(
               completion_id,task_id,goal_id,user_id,instance_id,task_version,
               operation_id,operation_version,claim_generation,selection_generation,memory_revision,
               criterion_sha256,result_sha256,query_sha256,reference_count,event_id)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (completion_id,command.task_id,proof.goal_id,uid,iid,version,command.operation_id,
         proof.operation_version,proof.claim_generation,proof.selection_generation,proof.memory_revision,
         proof.criterion_sha256,proof.result_sha256,proof.query_sha256,proof.reference_count,event))
    cur.execute(
        """UPDATE goal_tasks SET status='AGENT_VERIFIED',exclusive_only=false,
               version=%s,updated_at=clock_timestamp()
           WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
        (version,command.task_id,uid,iid))
    # No new owner lock after Memory. Revalidate exact evidence and current
    # Goal prerequisites at the same final boundary as ordinary completion.
    lock_scope(cur,uid,iid)
    cur.execute("SELECT revision FROM historical_recall_revisions WHERE user_id=%s AND instance_id=%s",(uid,iid))
    if cur.fetchone()["revision"]!=proof.memory_revision:
        raise VersionConflict("Task completion evidence revision changed")
    require_task_evidence(cur,actor,iid,stage)
    if any(not _goal_source_current(cur,g) for g in lineage):
        raise VersionConflict("research Task Goal source requires reassessment")
    _,effective,_,_=_confirmation_state(cur,actor,iid,[command.task_id])
    if not effective.get(command.task_id):
        raise VersionConflict("research Task completion evidence requires reassessment")
    return AgentTaskCompletionResult(task_id=command.task_id,completion_id=completion_id,
                                     version=version,event_id=event)
