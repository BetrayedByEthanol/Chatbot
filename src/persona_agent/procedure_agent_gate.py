"""Shared P3-04 task/run/step execution gate for the EXISTING P0 scheduler.

All checks are deterministic, bounded, and run under short DB transactions.
Only the registered read-only text.statistics capability is admitted.
"""
from datetime import datetime, timezone
from uuid import UUID

from .contracts import TrustedActor
from .runtime import PermissionDenied, VersionConflict
from .task_state import _active_goal_chain, _confirmation_state, _graph_read_lock
from .tool_contracts import SLOW_TOOL, PROCEDURE_AGENT_OPERATION
from .workflow_evidence import lock_scope,require_current


def prerequisite_snapshot(cur,actor,instance_id,task_id):
    unmet,effective,direct,confirmations=_confirmation_state(cur,actor,instance_id,[task_id])
    if unmet.get(task_id):
        raise VersionConflict("AGENT task dependency no longer effective")
    predecessors=direct.get(task_id,())
    if any(not effective.get(t) or t not in confirmations for t in predecessors):
        raise VersionConflict("AGENT task prerequisite confirmation unavailable")
    return {str(t):str(confirmations[t]) for t in sorted(predecessors,key=str)}


def require_agent_evidence_current(cur,stage,*,serialize=False,check_goal_alignment=True,
                                   check_method_alignment=True):
    """Recheck exact approval, pinned procedure and the approved DAG heads.

    Stage/graph/run/task locks are already held by the caller. Claim scans
    use read-only checks; actual dispatch/completion/reconciliation also
    serialize with Memory changes at their last controlled boundary.
    """
    uid,iid=stage["user_id"],stage["instance_id"]
    if serialize:
        lock_scope(cur,uid,iid)
        from .workflow_evidence import require_shared_run_evidence
        require_shared_run_evidence(cur,uid,iid,stage["run_id"])
    require_current(cur,uid,iid,"agent_grant",stage["operation_id"])
    require_current(cur,uid,iid,"run",stage["run_id"])
    observed=prerequisite_snapshot(cur,TrustedActor(user_id=uid,source_id="procedure.gate"),
                                   iid,stage["task_id"])
    pinned=stage["task_prerequisite_confirmations"]
    if pinned is None:
        if observed:
            raise VersionConflict("legacy AGENT grant has unknown prerequisite lineage")
    elif pinned!=observed:
        raise VersionConflict("AGENT task prerequisite confirmation changed")
    # Foreground approval/stage-only recovery does not itself grant P2.
    # Actual Background dispatch/completion/reconciliation requires current
    # contribution evidence all the way to the authenticated root. Late
    # calls under the Memory fence close the evidence-withdrawal race.
    if check_goal_alignment and stage["approved_background_epoch"] is not None:
        from .goal_alignment import goal_alignment
        cur.execute(
            """SELECT goal_id FROM goal_tasks
               WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
            (stage["task_id"],uid,iid))
        task=cur.fetchone()
        if task is None:
            raise VersionConflict("Background Goal target missing")
        decision,reason,versions=goal_alignment(cur,uid,iid,task["goal_id"])
        if decision!="ELIGIBLE":
            raise VersionConflict("Background Goal contribution requires reassessment: "+reason)
        if check_method_alignment:
            from .procedure_contribution import procedure_revision_issue
            issue=procedure_revision_issue(cur,uid,iid,stage["run_id"],task["goal_id"])
            if issue is not None:
                raise VersionConflict("Background Procedure contribution requires reassessment: "+issue)
        return versions
    return None


def require_execution_goal_dependencies(cur,stage):
    """Late Memory-fenced admission, never historical result acceptance.

    The contexts were built by the shared gate in THIS transaction, before
    acquiring any independent Goal row locks. Do not retain them across
    transactions or treat a satisfied projection as a new authorization.
    For P2, also require the exact ALIGN dependency snapshot; a different
    but now satisfied graph needs fresh certification, not implicit approval.
    """
    from .goal_dependency_readiness import (
        GoalDependencyBlocked,dependency_alignment_snapshot,dependency_pins_match,
    )
    contexts=stage["_execution_goal_dependencies"]
    background="_alignment_dependency_pins" in stage
    if not background and not any(context[1] for context in contexts):
        return
    actor=TrustedActor(user_id=stage["user_id"],source_id="procedure.gate")
    lock_scope(cur,stage["user_id"],stage["instance_id"])
    blocker,pins=dependency_alignment_snapshot(cur,actor,contexts)
    if blocker is not None:
        raise GoalDependencyBlocked("Goal dependencies not satisfied: "+blocker.reason)
    if background:
        if not dependency_pins_match(stage["_alignment_dependency_pins"],pins):
            raise VersionConflict("Background Goal dependency alignment pins changed")
        # At enqueue/claim, the earlier evidence check preceded resource
        # locks; revalidate the existing grant/contribution at this fence.
        require_agent_evidence_current(cur,stage)


def require_procedure_agent_gate(cur, operation: dict, *,
                                 allow_past_deadline_evidence: bool=False,
                                 allow_completed_background_evidence: bool=False,
                                 stage_only: bool=False,
                                 execution_admission: bool=False,
                                 claim_priority: bool=False) -> dict:
    """Return approved staging record or reject a stale task/run/capability.

    Caller holds selected persona authority (FOR SHARE) and, when applicable,
    the P0 operation row lock. Stage, Task and Run versions are checked again
    at enqueue, claim, before the read-only tool and at completion.
    Claim/dispatch and new P2 enqueue set execution_admission; their callers
    must consume the transaction-local contexts at the final admission fence.
    P1 enqueue, completion, reconciliation and consent retain their semantics.
    """
    if operation["operation_type"] != PROCEDURE_AGENT_OPERATION:
        raise PermissionDenied("not a registered procedure agent operation")
    user_id=operation["user_id"]
    instance_id=operation["instance_id"]
    operation_id=operation["operation_id"]
    cur.execute(
        """SELECT * FROM procedure_agent_operation_authorizations
           WHERE operation_id=%s AND user_id=%s AND instance_id=%s
             AND state='AUTHORIZED' FOR SHARE""",
        (operation_id,user_id,instance_id),
    )
    stage=cur.fetchone()
    if stage is None:
        raise PermissionDenied("procedure operation missing current approved authorization")
    historical_result=False
    if not stage_only:
        background=(operation.get("execution_policy")=="BACKGROUND_RESUMABLE")
        if background:
            if (operation.get("origin")!="GOAL"
                or operation.get("priority_class")!="P2"
                or operation.get("effect_class")!="READ_ONLY"
                or stage["approved_background_epoch"] is None):
                raise PermissionDenied("Background AGENT operation lacks user-approved P2 grant")
            historical_result=(
                allow_completed_background_evidence
                and operation.get("status")=="COMPLETED"
                and operation.get("effect_status")=="CONFIRMED"
                and stage["approved_background_epoch"]
                    ==operation.get("background_epoch")
            )
            if not historical_result:
                cur.execute(
                    """SELECT instance_id,generation,mode,background_epoch
                       FROM persona_selection WHERE user_id=%s FOR SHARE""",(user_id,),
                )
                selected=cur.fetchone()
                if (selected is None or selected["instance_id"]!=instance_id
                    or selected["mode"]!="BACKGROUND"
                    or stage["approved_background_epoch"]!=selected["background_epoch"]
                    or operation.get("background_epoch")!=selected["background_epoch"]):
                    raise VersionConflict("Background approval epoch no longer current")
                # Completion evidence was accepted under P0's live epoch
                # fence. Reconciliation is only a historical evidence write,
                # not permission to dispatch another Background tool action.
                from .operation_scheduler import _eligible_for_policy
                if not _eligible_for_policy(cur,operation,selected):
                    raise VersionConflict("Background task alignment revoked")
        elif stage["approved_background_epoch"] is not None:
            raise PermissionDenied("Background-only step grant cannot become P1 authority")
    expected={
        "task":stage["task_version"],
        "procedure_run":stage["run_version"],
        "procedure_step":stage["step_version"],
    }
    if (operation["task_id"]!=stage["task_id"]
        or operation["input_versions"]!=expected
        or operation["selection_generation"]!=stage["selection_generation"]
        or operation["operation_type"]!=PROCEDURE_AGENT_OPERATION):
        raise PermissionDenied("procedure operation does not match the approved task/run/step versions")

    _graph_read_lock(cur,TrustedActor(user_id=user_id,source_id="procedure.gate"),
                     instance_id)
    cur.execute(
        """SELECT * FROM procedure_runs WHERE run_id=%s
           AND user_id=%s AND instance_id=%s FOR SHARE""",
        (stage["run_id"],user_id,instance_id),
    )
    run=cur.fetchone()
    if (run is None or run["status"]!="ACTIVE"
        or run["version"]!=stage["run_version"]
        or run["task_id"]!=stage["task_id"]):
        raise VersionConflict("procedure run authority changed or run is inactive")
    cur.execute(
        """SELECT * FROM procedure_run_steps WHERE run_id=%s AND step_id=%s
           AND user_id=%s AND instance_id=%s FOR SHARE""",
        (stage["run_id"],stage["step_id"],user_id,instance_id),
    )
    step=cur.fetchone()
    if (step is None or step["executor"]!="AGENT"
        or step["capability"]!=SLOW_TOOL
        or step["version"]!=stage["step_version"]
        or step["status"] not in ("NOT_STARTED","FAILED","BLOCKED")):
        raise VersionConflict("AGENT step changed or is not pending execution")
    cur.execute(
        """SELECT * FROM goal_tasks WHERE task_id=%s
           AND user_id=%s AND instance_id=%s FOR SHARE""",
        (stage["task_id"],user_id,instance_id),
    )
    task=cur.fetchone()
    if (task is None or task["executor"]!="AGENT"
        or task["capability"]!=SLOW_TOOL
        or task["status"]!="PLANNED"
        or task["version"]!=stage["task_version"]
        or task["suspended"]):
        raise VersionConflict("task authority, capability or status changed")
    if (not allow_past_deadline_evidence
        and task["deadline"] is not None
        and task["deadline"]<=datetime.now(timezone.utc)):
        raise VersionConflict("task deadline expired")
    actor=TrustedActor(user_id=user_id,source_id="procedure.gate")
    if execution_admission:
        # Fence both independently owned run bindings. Lock the combined
        # ancestry/prerequisite union BEFORE the existing active-chain check.
        from .goal_dependency_readiness import lock_dependency_reads
        from .procedure_run_state import _run_goal_ids
        priority=None
        if claim_priority:
            from .operation_priority import prepare_claim_priority
            priority=prepare_claim_priority(cur,actor,instance_id,task)
        _,contexts=lock_dependency_reads(cur,actor,instance_id,
            _run_goal_ids(cur,actor,instance_id,run),
            additional_goal_ids=priority["extra_roots"] if priority else ())
        stage={**stage,"_execution_goal_dependencies":contexts}
        if priority is not None:
            stage["_claim_priority"]={**priority,"goals":contexts[0][3]}
    _active_goal_chain(cur,actor,instance_id,task["goal_id"])
    cur.execute(
        """SELECT 1 FROM goal_tasks WHERE user_id=%s AND instance_id=%s
             AND exclusive_only AND task_id<>%s LIMIT 1""",
        (user_id,instance_id,stage["task_id"]),
    )
    if cur.fetchone() is not None:
        raise VersionConflict("another task has exclusive priority")
    versions=require_agent_evidence_current(cur,stage,check_goal_alignment=not stage_only,
                                            check_method_alignment=not historical_result)
    if not stage_only and operation.get("execution_policy")=="BACKGROUND_RESUMABLE":
        if not historical_result:
            # The cheap policy prefilter ran before Goal row locks. Now
            # validate exact pins against the locked chain AND approved run.
            cur.execute(
                """SELECT goal_versions,goal_dependency_pins,procedure_run_id,procedure_run_version
                   FROM background_alignment_task_checks
                   WHERE user_id=%s AND instance_id=%s AND background_epoch=%s
                     AND task_id=%s AND decision='ELIGIBLE' AND task_version=%s""",
                (user_id,instance_id,stage["approved_background_epoch"],
                 stage["task_id"],stage["task_version"]),
            )
            checked=cur.fetchone()
            if (checked is None or checked["goal_versions"]!=versions
                or checked["procedure_run_id"]!=stage["run_id"]
                or checked["procedure_run_version"]!=stage["run_version"]):
                raise VersionConflict("Background Goal/Procedure alignment pins changed")
            if execution_admission:
                stage={**stage,"_alignment_dependency_pins":checked["goal_dependency_pins"]}
        # The new grant must carry valid source lineage at EVERY P0 fence;
        # the predecessor's old epoch is never an execution permission.
        from .procedure_agent_checkpoint import require_resume_lineage
        require_resume_lineage(cur,operation,step)
    return stage
