"""Read-only deeper subsystem diagnostics using durable owner evidence.

Historical findings, current source eligibility and executable authority
are separate. These bounded queries never call admission/claim paths,
mint an actor, infer missing evidence or expose stored free-text errors.
"""
from uuid import UUID

from .inspection import InspectionAction,_authorized_read
from .conversation_contracts import StaleConversation
from .memory_read_policy import capture_historical_read_fence,require_historical_read_fence
from .runtime import PermissionDenied,VersionConflict


def _scope(identity):
    return identity.user_id,identity.instance_id


def _read(connection,token,instance_id,query,*,live_bound_consent=False):
    def fenced(cur,identity):
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute("SET LOCAL lock_timeout='2s'")
        try:
            fence=capture_historical_read_fence(cur,*_scope(identity))
            cur.execute("SELECT clock_timestamp() AS now")
            now=cur.fetchone()["now"]
            value=query(cur,identity,now)
            require_historical_read_fence(cur,*_scope(identity),fence)
        except (StaleConversation,VersionConflict):
            raise PermissionDenied("diagnostic evidence changed or exceeds owner bound") from None
        return {**value,"observed_at":now,"evidence_revision":fence.revision,
                "execution_authorized":False,
                "semantics":"observed owner evidence, not a transactional admission or readiness certificate"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,fenced,
                            live_bound_consent=live_bound_consent)


def inspect_task_status(connection,token,instance_id,task_id):
    """Reuse Task completion predicate including transitive prerequisite pins."""
    if type(task_id) is not UUID:
        raise ValueError("invalid task ID")
    def query(cur,identity,now):
        from .task_state import _confirmation_state_for_scope
        from .goal_alignment import goal_alignment
        cur.execute(
            """SELECT t.task_id,t.goal_id,t.status,t.version,t.executor,t.suspended,
                      t.exclusive_only,t.run_after_task_id,t.deadline,
                      workflow_task_plan_current(t.user_id,t.instance_id,t.task_id) AS plan_current,
                      EXISTS(SELECT 1 FROM goal_tasks x WHERE x.user_id=t.user_id
                            AND x.instance_id=t.instance_id AND x.exclusive_only
                            AND x.task_id<>t.task_id) AS exclusive_other
               FROM goal_tasks t WHERE t.user_id=%s AND t.instance_id=%s AND t.task_id=%s""",
            (*_scope(identity),task_id))
        task=cur.fetchone()
        if task is None:
            raise PermissionDenied("inspection target unavailable")
        unmet,effective,direct,completion_ids=_confirmation_state_for_scope(cur,*_scope(identity),[task_id])
        decision,reason,versions=goal_alignment(cur,*_scope(identity),task["goal_id"])
        cur.execute(
            """SELECT report_id,report,classification_status,epistemic_status,recorded_at,
                      source_turn_id,event_id,
                      workflow_task_report_current(user_id,instance_id,report_id) AS source_current
               FROM task_outcome_reports WHERE user_id=%s AND instance_id=%s AND task_id=%s
               ORDER BY recorded_at DESC,report_id DESC LIMIT 1""",(*_scope(identity),task_id))
        report=cur.fetchone()
        cur.execute(
            """SELECT kind,completion_id,task_version FROM task_completion_identities
               WHERE user_id=%s AND instance_id=%s AND task_id=%s
               ORDER BY task_version DESC LIMIT 1""",(*_scope(identity),task_id))
        completion=cur.fetchone()
        # Explicit independent checks only. These are not a replacement for
        # the Task owner's complete dispatch/readiness gate.
        findings=[]
        if task["status"]!="PLANNED":
            findings.append("TASK_NOT_PLANNED")
        if not task["plan_current"]:
            findings.append("SOURCE_EVIDENCE_REQUIRES_REASSESSMENT")
        if task["suspended"]:
            findings.append("USER_SUSPENDED")
        if task["exclusive_other"]:
            findings.append("EXCLUSIVE_OTHER")
        if task["deadline"] is not None and task["deadline"]<=now:
            findings.append("DEADLINE_EXPIRED")
        if unmet.get(task_id):
            findings.append("PREREQUISITE_NOT_CONFIRMED")
        if task["status"] in ("USER_CONFIRMED","AGENT_VERIFIED") and not effective.get(task_id,False):
            findings.append("CONFIRMATION_REQUIRES_REASSESSMENT")
        if task["status"]=="USER_REPORTED_DONE":
            findings.append("AWAITING_USER_CONFIRMATION")
            if report is None or not report["source_current"]:
                findings.append("REPORT_REQUIRES_REASSESSMENT")
        if decision!="ELIGIBLE":
            findings.append(reason)
        if task["executor"]=="AGENT":
            findings.append("CAPABILITY_AND_PERMISSION_UNCHECKED")
        return {"task":dict(task),"latest_report":dict(report) if report else None,
                "latest_completion":dict(completion) if completion else None,
                "effective_completion":bool(effective.get(task_id,False)),
                "independently_verified":task["status"]=="AGENT_VERIFIED" and bool(effective.get(task_id,False)),
                "prerequisite_ids":sorted(direct.get(task_id,()),key=str),
                "unmet_dependencies":unmet.get(task_id,()),
                "goal_alignment":{"decision":decision,"reason":reason,"versions":versions},
                "observed_findings":findings,"complete_admission_check":False}
    return _read(connection,token,instance_id,query)


def inspect_goal_status(connection,token,instance_id,goal_id,*,live_bound_consent=False):
    if type(goal_id) is not UUID:
        raise ValueError("invalid goal ID")
    def query(cur,identity,now):
        from .goal_alignment import goal_alignment
        from .goal_outcome import (
            _goal_source_current,_read_lineage_for_scope,_lock_lineage_for_scope,
            _assessment_current_for_scope,_latest,
        )
        from .goal_lifecycle import _lifecycle_projection_for_scope
        from .goal_contracts import GoalOutcomeWindow
        from .task_state import _graph_read_lock_for_scope
        # Same lock order as the owner; do not activate or mint an actor.
        _graph_read_lock_for_scope(cur,*_scope(identity))
        chain=_read_lineage_for_scope(cur,*_scope(identity),goal_id)
        lineage,_=_lock_lineage_for_scope(cur,*_scope(identity),chain,write=False)
        goal=lineage[0]
        from .workflow_evidence import lock_scope
        lock_scope(cur,*_scope(identity))
        decision,reason,versions=goal_alignment(cur,*_scope(identity),goal_id)
        origin_current=(_goal_source_current(cur,goal) if goal["creation_authority"]=="USER_APPROVED" else None)
        cur.execute(
            """SELECT assessment_id,goal_version,disposition,basis,window_start_at,window_end_at,
                      task_id,completion_id,event_id,recorded_at
               FROM goal_outcome_assessments WHERE user_id=%s AND instance_id=%s AND goal_id=%s
               ORDER BY recorded_at DESC,assessment_id DESC LIMIT 21""",(*_scope(identity),goal_id))
        assessments=cur.fetchall()
        cur.execute(
            """SELECT closure_id,assessment_id,goal_version,event_id,recorded_at
               FROM goal_achievement_closures WHERE user_id=%s AND instance_id=%s AND goal_id=%s
               ORDER BY goal_version DESC LIMIT 1""",(*_scope(identity),goal_id))
        closure=cur.fetchone()
        lifecycle=_lifecycle_projection_for_scope(cur,identity.user_id,lineage)
        latest=None
        if assessments:
            row=assessments[0]
            window=GoalOutcomeWindow(start_at=row["window_start_at"],end_at=row["window_end_at"])
            exact=_latest(cur,goal,window)
            if exact is not None:
                current=_assessment_current_for_scope(cur,identity.user_id,lineage,exact)
                latest={"assessment_id":exact["assessment_id"],
                        "recorded_disposition":exact["disposition"],
                        "disposition":exact["disposition"] if current else "UNKNOWN",
                        "state":"CURRENT" if current else "REQUIRES_REASSESSMENT",
                        "basis":exact["basis"],"window_start_at":exact["window_start_at"],
                        "window_end_at":exact["window_end_at"]}
        return {"goal":{k:goal[k] for k in ("goal_id","parent_goal_id","depth","status","version","creation_authority")},
                "direct_origin_current":origin_current,
                "alignment":{"decision":decision,"reason":reason,"versions":versions},
                "recorded_assessments":[dict(r) for r in assessments[:20]],"assessments_truncated":len(assessments)>20,
                "latest_recorded_closure":dict(closure) if closure else None,
                "effective_achievement":lifecycle.effective_achievement,
                "achievement_status":"REQUIRES_REASSESSMENT" if lifecycle.needs_reassessment else ("CURRENT" if lifecycle.effective_achievement else "NOT_ACHIEVED"),
                "lifecycle":lifecycle.model_dump(),
                "latest_effective_assessment":latest}
    return _read(connection,token,instance_id,query,live_bound_consent=live_bound_consent)


def inspect_procedure_status(connection,token,instance_id,run_id):
    if type(run_id) is not UUID:
        raise ValueError("invalid run ID")
    def query(cur,identity,now):
        # Reuse the same qualification logic as the private run view;
        # remove content before the result is released by the guard.
        from .private_inspection import _run_steps
        value=_run_steps(cur,identity,run_id,include_content=False)
        return value
    return _read(connection,token,instance_id,query)


def inspect_alignment(connection,token,instance_id,epoch,*,limit=100,after_task=None):
    """Persisted ALIGN-01 ledger + version comparison, not a new ALIGN pass."""
    if (type(epoch) is not int or not 1<=epoch<=2**63-1 or
        type(limit) is not int or not 1<=limit<=200 or
        (after_task is not None and type(after_task) is not UUID)):
        raise ValueError("invalid alignment page")
    return _read(connection,token,instance_id,
        lambda cur,identity,now:_alignment_projection(cur,identity,epoch,limit,after_task))


def _alignment_projection(cur,identity,epoch,limit,after_task):
    scope=(*_scope(identity),epoch)
    cur.execute(
        """SELECT p.background_epoch,p.selection_generation,p.presence_revision,p.status,
                  p.preparation_stage,p.alignment_scanned_count,p.preparation_updated_at,
                  c.certified_at,c.checked_tasks,c.eligible_tasks,c.blocked_tasks,c.review_tasks,
                  coalesce(s.mode='BACKGROUND' AND s.background_epoch=p.background_epoch
                   AND s.generation=p.selection_generation,false) AS selected_epoch_matches
           FROM background_preparation_epochs p LEFT JOIN background_alignment_certificates c
             ON c.user_id=p.user_id AND c.instance_id=p.instance_id AND c.background_epoch=p.background_epoch
           LEFT JOIN persona_selection s ON s.user_id=p.user_id AND s.instance_id=p.instance_id
           WHERE p.user_id=%s AND p.instance_id=%s AND p.background_epoch=%s""",scope)
    head=cur.fetchone()
    if head is None:
        raise PermissionDenied("inspection target unavailable")
    cur.execute(
        """SELECT a.task_id,a.task_version,a.goal_id,a.procedure_run_id,a.procedure_run_version,
                  a.decision,a.reason,a.priority_rank,a.verified_at,
                  t.version AS observed_task_version,r.version AS observed_run_version,
                  (t.version=a.task_version) AS task_version_matches,
                  CASE WHEN a.procedure_run_id IS NOT NULL THEN r.version=a.procedure_run_version END AS run_version_matches,
                  NOT EXISTS (SELECT 1 FROM jsonb_each_text(a.goal_versions) pin
                     WHERE NOT EXISTS (SELECT 1 FROM goal_records g WHERE g.user_id=a.user_id
                        AND g.instance_id=a.instance_id AND g.goal_id::text=pin.key AND g.version::text=pin.value))
                     AS recorded_goal_versions_match,
                  (a.goal_dependency_pins IS NOT NULL) AS dependency_pins_recorded
           FROM background_alignment_task_checks a
           LEFT JOIN goal_tasks t ON t.task_id=a.task_id AND t.user_id=a.user_id AND t.instance_id=a.instance_id
           LEFT JOIN procedure_runs r ON r.run_id=a.procedure_run_id AND r.user_id=a.user_id AND r.instance_id=a.instance_id
           WHERE a.user_id=%s AND a.instance_id=%s AND a.background_epoch=%s
             AND (%s::uuid IS NULL OR a.task_id>%s)
           ORDER BY a.task_id LIMIT %s""",(*scope,after_task,after_task,limit+1))
    checks=cur.fetchall()
    cur.execute(
        """SELECT conversation_id,source_turn_id,source_sequence,domain,status,owner_ref,decided_at,created_at
           FROM background_critical_updates WHERE user_id=%s AND instance_id=%s AND background_epoch=%s
           ORDER BY created_at DESC,source_turn_id DESC LIMIT 21""",scope)
    critical=cur.fetchall()
    return {"epoch":dict(head),"records":[dict(r) for r in checks[:limit]],
            "next_after_task":checks[limit-1]["task_id"] if len(checks)>limit else None,
            "truncated":len(checks)>limit,
            "critical_updates":[dict(r) for r in critical[:20]],"critical_truncated":len(critical)>20,
            "current_admission":None,"coverage":"recorded findings and partial version matches; no dependency/lease reauthorization"}


def inspect_retrieval(connection,token,instance_id,turn_id):
    """Recorded recall outcome and feedback; no raw query, digest or refs JSON."""
    if type(turn_id) is not UUID:
        raise ValueError("invalid turn ID")
    def query(cur,identity,now):
        cur.execute("SELECT 1 FROM conversation_turns WHERE user_id=%s AND instance_id=%s AND turn_id=%s",
                    (*_scope(identity),turn_id))
        if cur.fetchone() is None:
            raise PermissionDenied("inspection target unavailable")
        cur.execute(
            """SELECT o.response_id,o.turn_id,o.route,o.outcome,o.clarification_suppressed,o.observed_at,
                      jsonb_array_length(o.evidence_refs) AS recorded_evidence_count,
                      workflow_source_current(o.user_id,o.instance_id,o.conversation_id,o.turn_id,NULL) AS request_current,
                      memory_recall_response_current(o.response_id,o.user_id,o.instance_id,o.conversation_id,o.turn_id) AS source_current
               FROM memory_recall_observations o WHERE o.user_id=%s AND o.instance_id=%s AND o.turn_id=%s""",
            (*_scope(identity),turn_id))
        row=cur.fetchone()
        feedback=[]
        if row:
            cur.execute(
                """SELECT feedback_id,feedback_turn_id,outcome,passage_ordinal,event_id,recorded_at,
                          workflow_source_current(user_id,instance_id,conversation_id,feedback_turn_id,NULL) AS source_current
                   FROM memory_retrieval_feedback WHERE user_id=%s AND instance_id=%s AND response_id=%s
                   ORDER BY recorded_at DESC,feedback_id DESC LIMIT 21""",(*_scope(identity),row["response_id"]))
            feedback=cur.fetchall()
        from .inspection_views import _diagnostic_refs
        ranking=_diagnostic_refs(cur,identity,turn_id=turn_id,limit=100,
                                 codes=["RETRIEVAL_STAGE","RETRIEVAL_CANDIDATE"])
        return {"observation":dict(row) if row else None,"feedback":[dict(r) for r in feedback[:20]],
                "feedback_truncated":len(feedback)>20,
                "candidate_ranking":ranking if ranking["records"] else None,
                "coverage":"canonical recall outcomes and retained actual topical ranking; absent telemetry is unknown"}
    return _read(connection,token,instance_id,query)
