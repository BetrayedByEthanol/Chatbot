"""Developer-facing bounded metadata projections behind the F1 guard.

These are explicit read models, not an unrestricted SQL console, a new owner
or a synthetic TrustedActor. All identifiers and SQL fragments below are
static developer-owned definitions; callers supply only typed query values.
Historical status is not inferred eligibility. Private values, source text,
arbitrary provider labels, payloads, result/checkpoint refs and worker errors
are deliberately absent. Currentness is labelled only where an existing
owner policy supplies it.
"""
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from .inspection import InspectionAction,_authorized_read
from .observability import _read_turn_trace
from .runtime import PermissionDenied


@dataclass(frozen=True,slots=True)
class PageCursor:
    at: datetime
    id: UUID

    def __post_init__(self):
        if (type(self.at) is not datetime or self.at.tzinfo is None
            or self.at.utcoffset() is None or type(self.id) is not UUID):
            raise ValueError("invalid inspection page cursor")


@dataclass(frozen=True,slots=True)
class ViewSpec:
    table: str
    id: str
    at: str
    columns: str


# Private content is not returned by any of these projections. Status fields
# are stored owner state, not claims of currently actionable authority.
_VIEWS={
    "conversation":ViewSpec("conversations","conversation_id","updated_at",
        "conversation_id,revision,next_sequence,last_input_turn_id,summary_watermark,cognitive_watermark,created_at,updated_at"),
    "turns":ViewSpec("conversation_turns","turn_id","created_at",
        "turn_id,conversation_id,sequence,status,selection_generation,created_at,updated_at"),
    "dialogue":ViewSpec("dialogue_threads","thread_id","updated_at",
        "thread_id,conversation_id,attention_status,resolution_status,origin_turn_id,last_turn_id,revision,updated_at"),
    "dialogue-acts":ViewSpec("dialogue_pending_acts","act_id","updated_at",
        "act_id,conversation_id,thread_id,kind,status,source_response_id,resolution_turn_id,updated_at"),
    "summaries":ViewSpec("conversation_summaries","summary_id","created_at",
        "summary_id,conversation_id,start_sequence,end_sequence,first_turn_id,last_turn_id,created_at"),
    "memory":ViewSpec("memory_records","memory_id","updated_at",
        "memory_id,memory_kind,record_status,version,source_conversation_id,source_turn_id,expires_at,updated_at"),
    "episodes":ViewSpec("memory_episodes","episode_id","created_at",
        "episode_id,summary_id,conversation_id,source_turn_id,source_sequence,created_at"),
    "thoughts":ViewSpec("cognitive_reflections","reflection_id","created_at",
        "reflection_id,operation_id,conversation_id,evidence_turn_id,related_reflection_id,kind,review_status,review_version,processed_through_sequence,created_at"),
    "intentions":ViewSpec("cognitive_intentions","intention_id","created_at",
        "intention_id,reflection_id,status,already_asked,expires_at,created_at"),
    "predictions":ViewSpec("cognitive_predictions","prediction_id","created_at",
        "prediction_id,operation_id,commitment_turn_id,expectation_revision_id,expectation_version,control_version,reset_generation,created_at,expires_at"),
    "goals":ViewSpec("goal_records","goal_id","updated_at",
        "goal_id,parent_goal_id,depth,status,version,horizon,target_at,evaluation_start_at,evaluation_end_at,created_at,updated_at,admin_approval_id"),
    "goal-relationships":ViewSpec("goal_relationships","relationship_id","updated_at",
        "relationship_id,goal_id,other_goal_id,relationship_kind,status,version,event_id,updated_at"),
    "strategies":ViewSpec("goal_strategies","strategy_id","created_at",
        "strategy_id,goal_id,status,origin,created_event_id,created_at"),
    "strategy-selections":ViewSpec("goal_strategy_selections","selection_id","recorded_at",
        "selection_id,goal_id,strategy_id,goal_version,event_id,recorded_at"),
    "goal-evidence":ViewSpec("goal_evidence","evidence_id","recorded_at",
        "evidence_id,goal_id,goal_version,classification_status,epistemic_status,source_turn_id,event_id,recorded_at"),
    "tasks":ViewSpec("goal_tasks","task_id","updated_at",
        "task_id,goal_id,status,version,executor,suspended,exclusive_only,preferred_over_task_id,run_after_task_id,deadline,updated_at"),
    "task-outcomes":ViewSpec("task_outcome_reports","report_id","recorded_at",
        "report_id,task_id,goal_id,classification_status,epistemic_status,source_turn_id,event_id,recorded_at"),
    "procedures":ViewSpec("personalized_procedures","variant_id","updated_at",
        "variant_id,template_id,goal_id,strategy_id,current_revision,suitability_status,updated_at"),
    "runs":ViewSpec("procedure_runs","run_id","updated_at",
        "run_id,template_id,template_version,variant_id,variant_revision,task_id,status,version,created_at,updated_at"),
    "operations":ViewSpec("operations","operation_id","updated_at",
        "operation_id,task_id,status,version,origin,execution_policy,priority_class,selection_generation,background_epoch,claim_generation,attempt_count,max_attempts,eligible_at,deadline,claimed_at,lease_until,effect_class,effect_status,(checkpoint_ref IS NOT NULL) AS has_checkpoint,(result_ref IS NOT NULL) AS has_result,(last_error IS NOT NULL) AS has_error,created_at,updated_at"),
    "tools":ViewSpec("conversation_tool_calls","tool_call_id","updated_at",
        "tool_call_id,conversation_id,turn_id,operation_id,admission_state,initial_reply_mode,followup_state,created_at,updated_at"),
    "notifications":ViewSpec("notification_occurrences","occurrence_id","available_at",
        "occurrence_id,intent_id,status,scheduled_for,available_at,snoozed_until,acknowledged_at"),
}
VIEW_NAMES=tuple(_VIEWS)


def _limit(limit):
    if type(limit) is not int or not 1<=limit<=200:
        raise ValueError("inspection limit must be 1..200")


def _scope(identity):
    return identity.user_id,identity.instance_id


def _page(cur,spec,identity,limit,before):
    # No user input selects a column, table or SQL expression.
    cur.execute(
        f"""SELECT {spec.columns} FROM {spec.table}
            WHERE user_id=%s AND instance_id=%s
              AND (%s::timestamptz IS NULL OR ({spec.at},{spec.id})<(%s,%s))
            ORDER BY {spec.at} DESC,{spec.id} DESC LIMIT %s""",
        (*_scope(identity),before.at if before else None,
         before.at if before else None,before.id if before else None,limit+1))
    rows=cur.fetchall()
    page=[dict(r) for r in rows[:limit]]
    cursor=None
    if len(rows)>limit:
        last=page[-1]
        cursor=PageCursor(last[spec.at],last[spec.id])
    return {"records":page,"next_before":cursor,"truncated":cursor is not None,
            "semantics":"stored metadata; not proof of current source eligibility"}


def inspect_state(connection,token,instance_id,view,*,limit=100,before=None):
    """One bounded page from a fixed owner-state projection."""
    _limit(limit)
    if type(view) is not str or view not in _VIEWS:
        raise ValueError("unknown inspection view")
    if before is not None and type(before) is not PageCursor:
        raise ValueError("invalid inspection page cursor")
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,
        lambda cur,identity:_page(cur,_VIEWS[view],identity,limit,before))


def _event_metadata(cur,identity,*,ids=(),operation_id=None,limit=32):
    # Bounded payload *matching* only; no payload or source values returned.
    cur.execute(
        """SELECT e.event_id,e.event_type,e.stream_id,e.stream_sequence,
                  e.recorded_at,e.correlation_id,e.causation_id,
                  o.outbox_id,o.dispatched_at
           FROM events e LEFT JOIN outbox o ON o.event_id=e.event_id
           WHERE e.user_id=%s AND e.instance_id=%s
             AND (e.event_id=ANY(%s::uuid[]) OR (%s::uuid IS NOT NULL AND
                  (e.correlation_id=%s OR e.payload->>'operation_id'=%s)))
           ORDER BY e.recorded_at,e.event_id LIMIT %s""",
        (*_scope(identity),list(ids),operation_id,operation_id,
         str(operation_id) if operation_id else None,limit+1))
    rows=cur.fetchall()
    return {"records":[dict(r) for r in rows[:limit]],"truncated":len(rows)>limit}


def _diagnostic_refs(cur,identity,*,turn_id=None,operation_id=None,limit=100,codes=None):
    cur.execute(
        """SELECT record_id,trace_id,recorded_at,severity,domain,code,outcome,reason,
                  turn_id,response_id,event_id,operation_id,profile_id,profile_revision,
                  route,duration_ms,message_count,context_chars,
                  context_category,processing_decision,source_type,source_id,candidate_rank,candidate_score_millionths,budget_chars,attempt
           FROM collected_diagnostics WHERE user_id=%s AND instance_id=%s
             AND expires_at>clock_timestamp() AND
               ((%s::uuid IS NOT NULL AND turn_id=%s)
                OR (%s::uuid IS NOT NULL AND operation_id=%s))
             AND (%s::text[] IS NULL OR code=ANY(%s::text[]))
           ORDER BY recorded_at,record_id LIMIT %s""",
        (*_scope(identity),turn_id,turn_id,operation_id,operation_id,codes,codes,limit+1))
    rows=cur.fetchall()
    return {"records":[dict(r) for r in rows[:limit]],"truncated":len(rows)>limit,
            "coverage":"retained collected metadata only; missing is not skipped"}


def _context(cur,identity,turn_id):
    cur.execute(
        """SELECT t.turn_id,t.conversation_id,t.sequence,r.response_id,r.context_revision,
                  l.historical_revision,l.next_expiry,l.legacy_unbound AS historical_legacy_unbound,
                  raw.source_turn_ids,raw.reusable AS raw_reusable,
                  raw.legacy_unbound AS raw_legacy_unbound,
                  CASE WHEN r.response_id IS NOT NULL THEN
                    response_lineage_current(r.response_id,t.user_id,t.instance_id)
                  END AS response_lineage_current
           FROM conversation_turns t LEFT JOIN conversation_responses r
             ON r.turn_id=t.turn_id AND r.user_id=t.user_id AND r.instance_id=t.instance_id
           LEFT JOIN conversation_response_lineage l
             ON l.response_id=r.response_id AND l.user_id=t.user_id AND l.instance_id=t.instance_id
           LEFT JOIN conversation_response_raw_lineage raw
             ON raw.response_id=r.response_id AND raw.user_id=t.user_id AND raw.instance_id=t.instance_id
           WHERE t.user_id=%s AND t.instance_id=%s AND t.turn_id=%s""",
        (*_scope(identity),turn_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("inspection target unavailable")
    from .model_admission import dispatch_metadata
    dispatches=dispatch_metadata(cur,*_scope(identity),source_kind="TURN",source_id=turn_id)
    allocations=[{"dispatch_id":d["dispatch_id"],"status":d["status"],
                  "allocation":d["context_allocation"]}
                 for d in dispatches["records"] if d["context_allocation"] is not None]
    return {"recorded":dict(row),"assembled_prompt":None,"token_allocation":None,
            "context_allocation":{"records":allocations,"truncated":dispatches["truncated"],
                "semantics":"dispatch-specific host characters; not provider tokens"},
            "processing":_diagnostic_refs(cur,identity,turn_id=turn_id,limit=200,
                codes=["CONTEXT_COMPONENT","CONTEXT_PREPARED","RETRIEVAL_STAGE","RETRIEVAL_CANDIDATE"]),
            "coverage":"recorded lineage and retained actual assembly observations; not a historical reconstruction"}


def inspect_context(connection,token,instance_id,turn_id):
    if type(turn_id) is not UUID:
        raise ValueError("invalid turn ID")
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,
        lambda cur,identity:_context(cur,identity,turn_id))


def trace_turn(connection,token,instance_id,turn_id):
    """Reuse the Conversation owner's durable timing and event correlation."""
    if type(turn_id) is not UUID:
        raise ValueError("invalid turn ID")
    def query(cur,identity):
        trace=_read_turn_trace(cur,identity.user_id,turn_id,instance_id=identity.instance_id)
        # Legacy provider labels are not a validated registry identity. Avoid
        # emitting arbitrary strings that might contain provider credentials.
        result=trace.model_dump(exclude={"model_id"})
        cur.execute(
            """SELECT operation_id,start_sequence,end_sequence,committed_at,created_at
               FROM cognitive_jobs WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
                 AND start_sequence<=%s AND end_sequence>=%s
               ORDER BY created_at DESC,operation_id DESC LIMIT 33""",
            (*_scope(identity),trace.conversation_id,trace.sequence,trace.sequence))
        jobs=cur.fetchall()
        from .model_admission import dispatch_metadata
        dispatches=dispatch_metadata(cur,*_scope(identity),source_kind="TURN",source_id=turn_id)
        # Exact owner result linkage, never guess from the newest attempt.
        profile=next((r for r in dispatches["records"] if r["owner_result_id"] is not None
                      and r["owner_result_id"]==trace.response_id),None)
        return {"turn":result,"events":_event_metadata(cur,identity,ids=trace.event_ids),
                "event_ids_owner_limit":32,
                "context":_context(cur,identity,turn_id),
                "cognitive_ranges":{"records":[dict(r) for r in jobs[:32]],"truncated":len(jobs)>32,
                    "semantics":"range overlap; not proof a specific turn caused a reflection"},
                "diagnostics":_diagnostic_refs(cur,identity,turn_id=turn_id,operation_id=trace.operation_id),
                "model_profile":({k:profile[k] for k in ("dispatch_id","profile_id","provider_id","registry_revision","workload")} if profile else None),
                "model_dispatches":dispatches,"first_token_ms":None,
                "token_usage":({k:profile[k] for k in ("input_tokens_reported","output_tokens_reported",
                    "cached_input_tokens_reported","reasoning_output_tokens_reported","invocation_duration_ms",
                    "usage_version")} if profile and profile["usage_version"] is not None else None),
                "coverage":"durable recorded stages and available collected telemetry; current reads, not historical replay"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def trace_operation(connection,token,instance_id,operation_id):
    if type(operation_id) is not UUID:
        raise ValueError("invalid operation ID")
    def query(cur,identity):
        spec=_VIEWS["operations"]
        cur.execute(
            f"""SELECT {spec.columns} FROM operations
                WHERE user_id=%s AND instance_id=%s AND operation_id=%s""",
            (*_scope(identity),operation_id))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("inspection target unavailable")
        cur.execute(
            """SELECT d.depends_on_id,o.status,o.version FROM operation_dependencies d
               JOIN operations o ON o.operation_id=d.depends_on_id
               WHERE d.operation_id=%s AND o.user_id=%s AND o.instance_id=%s
               ORDER BY d.depends_on_id LIMIT 201""",
            (operation_id,*_scope(identity)))
        deps=cur.fetchall()
        cur.execute(
            """SELECT operation_id,claim_generation,task_id,run_id,task_version,
                      run_version,step_version,selection_generation,background_epoch,boundary,created_at
               FROM procedure_agent_checkpoints WHERE user_id=%s AND instance_id=%s AND operation_id=%s
               ORDER BY claim_generation DESC LIMIT 33""",(*_scope(identity),operation_id))
        checkpoints=cur.fetchall()
        cur.execute(
            """SELECT operation_id,conversation_id,start_sequence,end_sequence,committed_at,created_at
               FROM cognitive_jobs WHERE user_id=%s AND instance_id=%s AND operation_id=%s""",
            (*_scope(identity),operation_id))
        cognition=cur.fetchone()
        cur.execute(
            """SELECT operation_id,conversation_id,start_sequence,end_sequence,summary_id,created_at
               FROM conversation_summary_jobs WHERE user_id=%s AND instance_id=%s AND operation_id=%s""",
            (*_scope(identity),operation_id))
        summary=cur.fetchone()
        cur.execute(
            """SELECT j.operation_id,j.goal_id,j.status,j.parent_version,j.expected_generation,j.background_epoch,
                      j.proposal_id,j.proposed_goal_id,p.status AS proposal_status,p.decision_method,
                      p.created_event_id,p.accepted_goal_event_id,j.staged_at,j.evaluated_at
               FROM goal_autonomy_jobs j LEFT JOIN goal_subgoal_proposals p
                 ON p.proposal_id=j.proposal_id AND p.user_id=j.user_id AND p.instance_id=j.instance_id
               WHERE j.user_id=%s AND j.instance_id=%s AND j.operation_id=%s""",
            (*_scope(identity),operation_id))
        goal_job=cur.fetchone()
        cur.execute(
            """SELECT operation_id,run_id,task_id,run_version,step_version,task_version,
                      state,capability,selection_generation,approved_background_epoch,
                      authorization_event_id,result_event_id,created_at
               FROM procedure_agent_operation_authorizations WHERE user_id=%s AND instance_id=%s AND operation_id=%s""",
            (*_scope(identity),operation_id))
        procedure_stage=cur.fetchone()
        from .model_admission import dispatch_metadata
        return {"operation":dict(row),
                "model_dispatches":dispatch_metadata(cur,*_scope(identity),source_kind="OPERATION",source_id=operation_id),
                "procedure_authorization":dict(procedure_stage) if procedure_stage else None,
                "goal_evaluation_job":dict(goal_job) if goal_job else None,
                "cognitive_job":dict(cognition) if cognition else None,
                "summary_job":dict(summary) if summary else None,"dependencies":{"records":[dict(r) for r in deps[:200]],"truncated":len(deps)>200},
                "checkpoints":{"records":[dict(r) for r in checkpoints[:32]],"truncated":len(checkpoints)>32},
                "events":_event_metadata(cur,identity,operation_id=operation_id),
                "diagnostics":_diagnostic_refs(cur,identity,operation_id=operation_id),
                "coverage":"stored state and correlated evidence; no operation execution or inferred reason"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def inspect_run_steps(connection,token,instance_id,run_id):
    if type(run_id) is not UUID:
        raise ValueError("invalid procedure run ID")
    def query(cur,identity):
        cur.execute("SELECT run_id,version,status FROM procedure_runs WHERE user_id=%s AND instance_id=%s AND run_id=%s",
                    (*_scope(identity),run_id))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("inspection target unavailable")
        cur.execute(
            """SELECT position,executor,status,version,last_step_event_id
               FROM procedure_run_steps WHERE user_id=%s AND instance_id=%s AND run_id=%s
               ORDER BY position LIMIT 21""",(*_scope(identity),run_id))
        steps=cur.fetchall()
        return {"run":dict(row),"steps":[dict(r) for r in steps[:20]],"truncated":len(steps)>20,
                "semantics":"stored progress; not an evidence-eligibility decision"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def inspect_task_dependencies(connection,token,instance_id,task_id):
    if type(task_id) is not UUID:
        raise ValueError("invalid task ID")
    def query(cur,identity):
        cur.execute("SELECT task_id,goal_id,version,status FROM goal_tasks WHERE user_id=%s AND instance_id=%s AND task_id=%s",
                    (*_scope(identity),task_id))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("inspection target unavailable")
        cur.execute(
            """SELECT d.prerequisite_task_id,t.status,t.version,d.event_id
               FROM task_dependencies d JOIN goal_tasks t ON t.task_id=d.prerequisite_task_id
                 AND t.user_id=d.user_id AND t.instance_id=d.instance_id
               WHERE d.user_id=%s AND d.instance_id=%s AND d.task_id=%s
               ORDER BY d.prerequisite_task_id LIMIT 201""",(*_scope(identity),task_id))
        deps=cur.fetchall()
        return {"task":dict(row),"dependencies":[dict(r) for r in deps[:200]],"truncated":len(deps)>200,
                "semantics":"stored edges and status; not a readiness decision"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def inspect_background(connection,token,instance_id,*,limit=20):
    _limit(limit)
    def query(cur,identity):
        cur.execute(
            """SELECT p.background_epoch,p.selection_generation,p.presence_revision,
                      p.status,p.preparation_stage,p.preparation_updated_at,p.captured_conversation_count,
                      p.created_at,p.superseded_at,c.checked_tasks,c.eligible_tasks,c.blocked_tasks,
                      c.review_tasks,c.certified_at
               FROM background_preparation_epochs p LEFT JOIN background_alignment_certificates c
                 ON c.user_id=p.user_id AND c.instance_id=p.instance_id AND c.background_epoch=p.background_epoch
               WHERE p.user_id=%s AND p.instance_id=%s ORDER BY p.background_epoch DESC LIMIT %s""",
            (*_scope(identity),limit+1))
        rows=cur.fetchall()
        return {"records":[dict(r) for r in rows[:limit]],"truncated":len(rows)>limit,
                "semantics":"historical preparation/certification; not current P2 admission authority"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def inspect_state_heads(connection,token,instance_id,view):
    """Metadata-only emotion and relationship heads, not private affect values."""
    specs={
        "emotions":("persona_emotion_state","version,last_source_at,updated_at,evidence_revision,evidence_next_expiry"),
        "relationship":("relationship_state","version,last_interaction_at,updated_at,evidence_revision,evidence_next_expiry"),
    }
    if view not in specs:
        raise ValueError("unknown state head")
    table,columns=specs[view]
    def query(cur,identity):
        cur.execute(f"SELECT {columns} FROM {table} WHERE user_id=%s AND instance_id=%s",_scope(identity))
        row=cur.fetchone()
        return {"stored_head":dict(row) if row else None,"private_values":None,
                "coverage":"metadata only; current owner-projected values and expressed affect not returned"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def inspect_unavailable(connection,token,instance_id,view):
    """Report unimplemented registry/usage surfaces without guessing config."""
    if view not in ("models","budgets"):
        raise ValueError("unknown unavailable view")
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,
        lambda cur,identity:{"view":view,"available":False,
            "reason":"registry and normalized budget accounting are planned for F3/F4"})


def inspect_doctor(connection,token,instance_id):
    """Authenticated local DB/schema check; no provider probes or activation."""
    def query(cur,identity):
        cur.execute(
            """SELECT i.version,coalesce(s.mode,'INACTIVE') AS mode
               FROM persona_instances i LEFT JOIN persona_selection s
                 ON s.user_id=i.user_id AND s.instance_id=i.id
               WHERE i.user_id=%s AND i.id=%s""",_scope(identity))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("inspection target unavailable")
        cur.execute(
            """SELECT EXISTS (
                 SELECT 1 FROM information_schema.columns
                 WHERE table_schema=current_schema() AND table_name='collected_diagnostics'
                   AND column_name='collection_sequence'
               ) AS diagnostic_tail_schema,
               EXISTS (
                 SELECT 1 FROM information_schema.columns
                 WHERE table_schema=current_schema() AND table_name='collected_diagnostics'
                   AND column_name='duration_ms'
               ) AS diagnostic_measurements_schema,
               EXISTS (
                 SELECT 1 FROM information_schema.columns
                 WHERE table_schema=current_schema() AND table_name='conversation_responses'
                   AND column_name='reaction_hint'
               ) AS reaction_hint_schema,
               EXISTS (
                 SELECT 1 FROM information_schema.columns
                 WHERE table_schema=current_schema() AND table_name='collected_diagnostics'
                   AND column_name='context_category'
               ) AS processing_diagnostics_schema,
               to_regclass('model_registry_revisions') IS NOT NULL AS model_registry_schema,
               to_regclass('model_dispatches') IS NOT NULL AS model_dispatch_schema,
               to_regclass('inspection_consents') IS NOT NULL AS consent_schema""")
        schema=cur.fetchone()
        head=None
        if schema["diagnostic_tail_schema"]:
            cur.execute(
                """SELECT last_sequence FROM diagnostic_collection_scopes
                   WHERE user_id=%s AND instance_id=%s""",_scope(identity))
            head=cur.fetchone()
        return {"database":"REACHABLE","authorization":"GRANTED","instance":dict(row),
                "schema":dict(schema),"collected_high_watermark":head["last_sequence"] if head else None,
                "provider":"NOT_CHECKED","workers":"NOT_CHECKED",
                "note":"no active health probe or persona activation"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)
