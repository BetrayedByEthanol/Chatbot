"""Metadata-only, bounded dependency inventory for pending Memory erasure.

This is a planning snapshot, not an exhaustive dependency closure, retention
approval, or an erasure authorization. No content leaves the owner queries.
All SQL relations and predicates below are fixed internal contracts; callers
supply only the exact pending request identity and trusted operator scope.
"""
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict
from .operator_retention import _latest
from .memory_erasure_contracts import MemoryErasurePlanRequest

SOURCE_LIMIT=128
ROW_LIMIT=256
INVENTORY_VERSION=4

# Every standalone relation query uses the same fixed scope predicate.
_SCOPE="a.user_id=%(uid)s AND a.instance_id=%(iid)s"
_SLOT="(a.memory_kind,a.subject_key,a.predicate_key)=(%(kind)s,%(subject)s,%(predicate)s)"
_TURN="a.source_turn_id=ANY(%(turns)s::uuid[])"
_RANGE="""EXISTS(SELECT 1 FROM conversation_turns t
                 WHERE t.user_id=a.user_id AND t.instance_id=a.instance_id
                 AND t.conversation_id=a.conversation_id
                 AND t.turn_id=ANY(%(turns)s::uuid[])
                 AND t.sequence BETWEEN a.start_sequence AND a.end_sequence)"""
_RECALL="""a.evidence_refs @> jsonb_build_array(jsonb_build_object(
                    'kind','MEMORY','id',%(mid)s::text))"""
_SOURCE_SELECTS=(
    ("memory_records","a.memory_id=%(mid)s"),
    ("memory_revisions","a.memory_id=%(mid)s"),
    ("memory_claim_support","a.memory_id=%(mid)s"),
    ("memory_extraction_candidates",f"(a.target_memory_id=%(mid)s OR {_SLOT})"),
    ("memory_model_candidates",f"(a.approved_memory_id=%(mid)s OR {_SLOT})"),
    ("explicit_memory_reports",_SLOT),
    ("memory_meaning_change_notices","%(kind)s='PERSONAL_MEANING' AND %(subject)s='user' AND a.predicate_key=%(predicate)s"),
)
_UNRESOLVED=(
    ("MEMORY","Unlinked or semantic duplicate claims, every revision/candidate/support copy, entity and pattern chains, index rebuild and old-source admission fences."),
    ("CONVERSATION","Shared turns containing unrelated evidence, full generated/delivered text and nested followups, range/legacy lineage, summaries, cached replies and dialogue dependencies."),
    ("COGNITION_AFFECT_RELATIONSHIP","Transitive reflection, prediction, intention, affect and relationship projections; late inference commits and derived evidence."),
    ("GOAL_TASK_PROCEDURE","Transitive workflow evidence, approved goals/tasks/methods, shared templates and provider/research copies; avoid unrelated approved-state destruction."),
    ("RUNTIME_AUDIT","Event payloads and references beyond the fixed fields, receipts, pending consumers, operation results, notification/audio and diagnostic copies."),
    ("EXTERNAL_AND_PHYSICAL","Process buffers, exports, external indexes, provider stores, WAL, backups, replicas and restore-time erasure replay."),
)
_REQUIRED_APPROVALS=(
    "DEPLOYMENT_POLICY_AND_PROCESSING_BASIS",
    "EXACT_SOURCE_AND_SHARED_EVIDENCE_DISPOSITION",
    "OWNER_SPECIFIC_ERASURE_AND_LATE_WRITE_CONTRACTS",
    "AUDIT_RETENTION_AND_REPLAY_CONTRACT",
    "EXTERNAL_COPY_INVENTORY_AND_RESTORE_PLAN",
    "FRESH_EXACT_ERASURE_AUTHORIZATION_AFTER_REVALIDATION",
)

class _Inventory:
    def __init__(self,cur,params):
        self.cur=cur
        self.params=params
        self.groups=[]
        self.truncated=[]
        self.deadline=monotonic()+5

    def _execute(self,sql,*,limit=None):
        limit=ROW_LIMIT if limit is None else limit
        if monotonic()>=self.deadline:
            raise VersionConflict("memory erasure inventory exceeded time budget")
        self.cur.execute(sql,{**self.params,"cap":limit+1})
        return self.cur.fetchall()

    def _record(self,name,owner,basis,n,limit):
        truncated=n>limit
        if truncated:
            self.truncated.append(name+":"+basis)
        self.groups.append({"surface":name,"owner":owner,"match_basis":basis,
                            "observed_count_lower_bound":n,"truncated":truncated})

    def count(self,table,owner,basis,condition):
        rows=self._execute(f"""SELECT count(*) AS n FROM (
            SELECT 1 FROM {table} a WHERE {_SCOPE} AND ({condition}) LIMIT %(cap)s
        ) bounded""")
        self._record(table,owner,basis,rows[0]["n"],ROW_LIMIT)

    def ids(self,name,owner,basis,sql,*,limit=None):
        limit=ROW_LIMIT if limit is None else limit
        rows=self._execute(sql+" ORDER BY id LIMIT %(cap)s",limit=limit)
        self._record(name,owner,basis,len(rows),limit)
        return [r["id"] for r in rows[:limit]]

    def scoped_ids(self,table,key,owner,basis,condition):
        return self.ids(table,owner,basis,
            f"SELECT DISTINCT a.{key} AS id FROM {table} a WHERE {_SCOPE} AND ({condition})")

    def collect(self):
        p=self.params
        # The exact owner lineage plus same-slot candidates/reports (which
        # may be unrelated newer evidence) seed a conservative source set.
        # Do not match on text or infer that each candidate is an actual copy.
        union=" UNION ".join(f"SELECT a.source_turn_id AS id FROM {table} a WHERE {_SCOPE} AND ({condition})"
                             for table,condition in _SOURCE_SELECTS)
        p["turns"]=self.ids("source_turn_anchors","CONVERSATION","DIRECT_OR_SAME_SLOT",
            f"""SELECT DISTINCT t.turn_id AS id FROM ({union}) anchors
                JOIN conversation_turns t ON t.turn_id=anchors.id
                WHERE t.user_id=%(uid)s AND t.instance_id=%(iid)s""",limit=SOURCE_LIMIT)
        for table,condition,basis in (
            ("memory_records","a.memory_id=%(mid)s","EXACT_MEMORY_ID"),
            ("memory_revisions","a.memory_id=%(mid)s","EXACT_MEMORY_ID"),
            ("memory_claim_support","a.memory_id=%(mid)s","EXACT_MEMORY_ID"),
            ("memory_meaning_components","a.memory_id=%(mid)s","EXACT_MEMORY_ID"),
            ("memory_meaning_associations","a.memory_id=%(mid)s","EXACT_MEMORY_ID"),
            ("memory_extraction_candidates",f"a.target_memory_id=%(mid)s OR {_SLOT}","TARGET_OR_SAME_SLOT"),
            ("memory_model_candidates",f"a.approved_memory_id=%(mid)s OR {_SLOT}","TARGET_OR_SAME_SLOT"),
            ("explicit_memory_reports",_SLOT,"SAME_SLOT"),
            ("memory_meaning_change_notices","%(kind)s='PERSONAL_MEANING' AND %(subject)s='user' AND a.predicate_key=%(predicate)s","SAME_MEANING_SLOT"),
            ("memory_records","a.memory_id<>%(mid)s AND "+_TURN,"SHARED_SOURCE_REVIEW"),
            ("memory_revisions","a.memory_id<>%(mid)s AND "+_TURN,"SHARED_SOURCE_REVIEW"),
            ("memory_claim_support","a.memory_id<>%(mid)s AND "+_TURN,"SHARED_SOURCE_REVIEW"),
            ("memory_experience_markers",_TURN,"SHARED_SOURCE_REVIEW"),
            ("memory_entity_revisions",_TURN,"SHARED_SOURCE_REVIEW"),
            ("memory_entity_relationship_revisions",_TURN,"SHARED_SOURCE_REVIEW"),
        ):
            self.count(table,"MEMORY",basis,condition)
        # Exact response bindings and recall references; broad historical
        # fences cannot attribute an individual fact, so report separately.
        p["responses"]=self.scoped_ids("conversation_responses","response_id","CONVERSATION",
            "SOURCE_OR_TRACKED_REFERENCE",f"""a.turn_id=ANY(%(turns)s::uuid[])
            OR EXISTS(SELECT 1 FROM conversation_response_raw_lineage l
                WHERE l.user_id=a.user_id AND l.instance_id=a.instance_id AND l.response_id=a.response_id
                  AND l.source_turn_ids && %(turns)s::uuid[])
            OR EXISTS(SELECT 1 FROM memory_recall_observations o
                WHERE o.user_id=a.user_id AND o.instance_id=a.instance_id AND o.response_id=a.response_id
                  AND o.evidence_refs @> jsonb_build_array(jsonb_build_object('kind','MEMORY','id',%(mid)s::text)))""")
        self.count("conversation_response_lineage","CONVERSATION","BROAD_OR_LEGACY_SCOPE_ONLY",
                   "a.historical_revision IS NOT NULL OR a.legacy_unbound")
        self.count("conversation_response_raw_lineage","CONVERSATION","TRACKED_SOURCE_ARRAY",
                   "a.source_turn_ids && %(turns)s::uuid[]")
        self.count("conversation_response_raw_lineage","CONVERSATION","LEGACY_SCOPE_ONLY","a.legacy_unbound")
        self.count("conversation_assistant_followups","CONVERSATION","SOURCE_OR_DELIVERY_TURN",
                   "a.turn_id=ANY(%(turns)s::uuid[]) OR a.delivery_turn_id=ANY(%(turns)s::uuid[])")
        self.count("conversation_tool_calls","CONVERSATION","SOURCE_TURN","a.turn_id=ANY(%(turns)s::uuid[])")
        self.count("memory_recall_observations","MEMORY","EXACT_MEMORY_REF",_RECALL)
        self.count("memory_retrieval_feedback","MEMORY","LINKED_RESPONSE_OR_SOURCE",
                   "a.response_id=ANY(%(responses)s::uuid[]) OR a.feedback_turn_id=ANY(%(turns)s::uuid[])")
        p["summaries"]=self.scoped_ids("conversation_summaries","summary_id","CONVERSATION",
            "EXACT_TURN_ARRAY_OR_LEGACY_RANGE",f"a.source_turn_ids && %(turns)s::uuid[] OR (a.source_turn_ids IS NULL AND {_RANGE})")
        self.count("conversation_summaries","CONVERSATION","LEGACY_RANGE_ONLY",f"a.source_turn_ids IS NULL AND {_RANGE}")
        self.count("conversation_summary_jobs","CONVERSATION","SOURCE_RANGE_REVIEW",_RANGE)
        p["episodes"]=self.scoped_ids("memory_episodes","episode_id","MEMORY","SOURCE_OR_LINKED_SUMMARY",
            _TURN+" OR a.summary_id=ANY(%(summaries)s::uuid[])")
        self.count("memory_episode_pattern_evidence","MEMORY","LINKED_EPISODE",
                   "a.episode_id=ANY(%(episodes)s::uuid[])")
        p["patterns"]=self.ids("pattern_id_anchors","MEMORY","LINKED_EPISODE",
            f"""SELECT DISTINCT a.pattern_id AS id FROM memory_episode_pattern_evidence a
                WHERE {_SCOPE} AND a.episode_id=ANY(%(episodes)s::uuid[])""")
        self.count("memory_episode_patterns","MEMORY","LINKED_PATTERN_ID","a.pattern_id=ANY(%(patterns)s::uuid[])")
        self.count("memory_entity_evidence_links","MEMORY","MEMORY_EPISODE_OR_SHARED_SOURCE",
                   "a.memory_id=%(mid)s OR a.episode_id=ANY(%(episodes)s::uuid[]) OR "+_TURN)
        p["jobs"]=self.scoped_ids("cognitive_jobs","operation_id","COGNITION",
            "TRACKED_SOURCE_OR_RANGE_REVIEW",f"""a.source_turn_ids && %(turns)s::uuid[]
            OR a.source_episode_ids && %(episodes)s::uuid[]
            OR (a.source_turn_ids IS NULL AND {_RANGE})""")
        p["reflections"]=self.scoped_ids("cognitive_reflections","reflection_id","COGNITION",
            "DIRECT_EVIDENCE_OR_LINKED_JOB","a.evidence_turn_id=ANY(%(turns)s::uuid[]) OR a.operation_id=ANY(%(jobs)s::uuid[])")
        self.count("cognitive_intentions","COGNITION","LINKED_REFLECTION","a.reflection_id=ANY(%(reflections)s::uuid[])")
        for table,owner,condition in (
            ("emotion_appraisals","EMOTION",_TURN),
            ("relationship_observations","RELATIONSHIP",_TURN),
            ("relationship_preferences","RELATIONSHIP",_TURN),
            ("relationship_preference_revisions","RELATIONSHIP",_TURN),
            ("dialogue_threads","CONVERSATION","a.origin_turn_id=ANY(%(turns)s::uuid[]) OR a.last_turn_id=ANY(%(turns)s::uuid[])"),
            ("dialogue_referents","CONVERSATION",_TURN),
            ("dialogue_pending_acts","CONVERSATION","a.source_response_id=ANY(%(responses)s::uuid[]) OR a.resolution_turn_id=ANY(%(turns)s::uuid[])"),
            ("goal_records","GOAL",_TURN),
            ("goal_evidence","GOAL",_TURN),
            ("goal_strategies","GOAL",_TURN),
            ("goal_strategy_selections","GOAL",_TURN),
            ("goal_status_revisions","GOAL",_TURN),
            ("goal_tasks","TASK",_TURN+" OR a.approval_turn_id=ANY(%(turns)s::uuid[])"),
            ("task_outcome_reports","TASK",_TURN+" OR a.approval_turn_id=ANY(%(turns)s::uuid[])"),
            ("task_user_confirmations","TASK",_TURN+" OR a.approval_turn_id=ANY(%(turns)s::uuid[])"),
            ("task_priority_rules","TASK",_TURN+" OR a.approval_turn_id=ANY(%(turns)s::uuid[])"),
            ("personalized_procedure_revisions","PROCEDURE",_TURN+" OR a.approval_turn_id=ANY(%(turns)s::uuid[])"),
            ("procedure_agent_operation_authorizations","PROCEDURE",_TURN+" OR a.approval_turn_id=ANY(%(turns)s::uuid[])"),
            ("procedure_runs","PROCEDURE",_TURN+" OR a.approval_turn_id=ANY(%(turns)s::uuid[])"),
            ("procedure_run_step_events","PROCEDURE",_TURN+" OR a.approval_turn_id=ANY(%(turns)s::uuid[]) OR a.response_id=ANY(%(responses)s::uuid[])"),
        ):
            self.count(table,owner,"DIRECT_SOURCE_OR_LINK_REVIEW",condition)
        # Shared definitions have distinct publisher scope columns. Count
        # only this source owner's versions; never expand other publishers'
        # or consumers' private records from a shared template identity.
        rows=self._execute("""SELECT count(*) AS n FROM (
            SELECT 1 FROM procedure_template_versions a
            WHERE a.source_user_id=%(uid)s AND a.source_instance_id=%(iid)s
              AND (a.source_turn_id=ANY(%(turns)s::uuid[]) OR a.approval_turn_id=ANY(%(turns)s::uuid[]))
            LIMIT %(cap)s) bounded""")
        self._record("procedure_template_versions","PROCEDURE","PUBLISHER_SOURCE_REVIEW",rows[0]["n"],ROW_LIMIT)
        # Only known top-level payload keys and explicit owner event links.
        # No raw payload scan/export and no claim of transitive event closure.
        p["turn_text"]=[str(x) for x in p["turns"]]
        p["response_text"]=[str(x) for x in p["responses"]]
        p["events"]=self.scoped_ids("events","event_id","RUNTIME","KNOWN_EVENT_OR_TOP_LEVEL_REFERENCE",
            """a.payload->>'memory_id'=%(mid)s::text
               OR a.payload->>'turn_id'=ANY(%(turn_text)s::text[])
               OR a.payload->>'source_turn_id'=ANY(%(turn_text)s::text[])
               OR a.payload->>'evidence_turn_id'=ANY(%(turn_text)s::text[])
               OR a.payload->>'prior_source_turn_id'=ANY(%(turn_text)s::text[])
               OR a.payload->>'response_id'=ANY(%(response_text)s::text[])
               OR EXISTS(SELECT 1 FROM memory_revisions r WHERE r.user_id=a.user_id
                   AND r.instance_id=a.instance_id AND r.memory_id=%(mid)s AND r.event_id=a.event_id)
               OR EXISTS(SELECT 1 FROM memory_erasure_requests r WHERE r.user_id=a.user_id
                   AND r.instance_id=a.instance_id AND r.memory_id=%(mid)s AND r.event_id=a.event_id)""")
        for table in ("outbox","event_deliveries"):
            # These tables have no independent tenant columns. Revalidate
            # every event reference against the scoped authoritative event.
            rows=self._execute(f"""SELECT count(*) AS n FROM (
                SELECT 1 FROM {table} d JOIN events a ON a.event_id=d.event_id
                WHERE {_SCOPE} AND a.event_id=ANY(%(events)s::uuid[]) LIMIT %(cap)s
            ) bounded""")
            self._record(table,"RUNTIME","LINKED_EVENT",rows[0]["n"],ROW_LIMIT)
        self.count("command_receipts","RUNTIME","LINKED_EVENT","a.event_id=ANY(%(events)s::uuid[])")
        self.count("collected_diagnostics","DIAGNOSTICS","KNOWN_METADATA_REFERENCE",
                   """a.turn_id=ANY(%(turns)s::uuid[]) OR a.response_id=ANY(%(responses)s::uuid[])
                      OR a.event_id=ANY(%(events)s::uuid[])
                      OR a.operation_id=ANY(%(jobs)s::uuid[])
                      OR a.source_id=%(mid)s""")
        self.count("model_dispatches","MODEL_ROUTING","KNOWN_CAUSAL_REFERENCE",
                   """(a.source_kind='TURN' AND a.source_id=ANY(%(turns)s::uuid[]))
                      OR (a.source_kind='OPERATION' AND a.source_id=ANY(%(jobs)s::uuid[]))
                      OR a.owner_result_id=ANY(%(responses)s::uuid[])""")
        self.count("operational_admin_approvals","GOVERNANCE","EXACT_MEMORY_ADMIN_TARGET",
                   "a.target_id=%(mid)s AND a.action IN ('RETRACT_MEMORY','CORRECT_MEMORY_FROM_TURN','REQUEST_MEMORY_ERASURE')")
        self.count("memory_retention_reviews","GOVERNANCE","EXACT_MEMORY_ID","a.memory_id=%(mid)s")
        self.count("operations","RUNTIME","PENDING_SCOPE_ONLY_NOT_ATTRIBUTED",
                   "a.status IN ('QUEUED','RUNNING','RETRY_WAIT','SUSPEND_REQUESTED','SUSPENDED','CANCEL_REQUESTED')")


def preview_memory_erasure_plan(connection,authority,request):
    require_idle(connection)
    _authority(authority)
    if type(request) is not MemoryErasurePlanRequest:
        raise TypeError("expected exact Memory erasure planning request")
    request=MemoryErasurePlanRequest.model_validate_json(request.model_dump_json())
    uid,iid=authority.user_id,authority.instance_id
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cur.execute("SET LOCAL lock_timeout='1s'")
            cur.execute("SET LOCAL statement_timeout='2s'")
            _scope(cur,uid,iid)
            cur.execute("""SELECT m.memory_kind,m.subject_key,m.predicate_key,m.version,m.record_status,m.content_state,
                           e.status AS erasure_status,e.recorded_at AS requested_at,
                           transaction_timestamp() AS observed_at
                           FROM memory_erasure_requests e JOIN memory_records m
                             ON m.memory_id=e.memory_id AND m.user_id=e.user_id AND m.instance_id=e.instance_id
                           WHERE e.user_id=%s AND e.instance_id=%s AND e.memory_id=%s
                             AND e.request_id=%s AND e.requested_version=%s""",
                        (uid,iid,request.memory_id,request.erasure_request_id,request.requested_version))
            row=cur.fetchone()
            if row is None:
                raise PermissionDenied("exact pending Memory erasure request unavailable")
            target_current=(row["version"]==request.requested_version and row["record_status"]=="RETRACTED"
                            and row["content_state"]=="PRESENT")
            review=_latest(cur,authority,request.memory_id)
            cur.execute("""SELECT revision FROM historical_recall_revisions
                           WHERE user_id=%s AND instance_id=%s""",(uid,iid))
            historical=cur.fetchone()
            inv=_Inventory(cur,dict(uid=uid,iid=iid,mid=request.memory_id,
                kind=row["memory_kind"],subject=row["subject_key"],predicate=row["predicate_key"]))
            inv.collect()
            cur.execute("""SELECT t.turn_id,t.conversation_id,
                           NOT source_not_withdrawn(t.user_id,t.instance_id,t.turn_id) AS withdrawn,
                           (EXISTS(SELECT 1 FROM memory_revisions r WHERE r.user_id=t.user_id
                               AND r.instance_id=t.instance_id AND r.memory_id=%(mid)s
                               AND r.source_conversation_id=t.conversation_id AND r.source_turn_id=t.turn_id)
                            OR EXISTS(SELECT 1 FROM memory_claim_support r WHERE r.user_id=t.user_id
                               AND r.instance_id=t.instance_id AND r.memory_id=%(mid)s
                               AND r.conversation_id=t.conversation_id AND r.source_turn_id=t.turn_id))
                           AS direct_revision_or_support
                           FROM conversation_turns t WHERE t.user_id=%(uid)s AND t.instance_id=%(iid)s
                             AND t.turn_id=ANY(%(turns)s::uuid[]) ORDER BY t.turn_id""",inv.params)
            sources=[{"source_turn_id":str(r["turn_id"]),"conversation_id":str(r["conversation_id"]),
                       "withdrawn":r["withdrawn"],"direct_revision_or_support":r["direct_revision_or_support"]}
                     for r in cur.fetchall()]
            withdrawn=[r["source_turn_id"] for r in sources if r["withdrawn"]]
            cur.execute("""SELECT request_id,manifest_version,review_revision,historical_revision,fence_revision,recorded_at
                           FROM memory_erasure_preparations WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",
                        (uid,iid,request.memory_id))
            prepared=cur.fetchone()
            preparation=None if prepared is None else {
                "state":"PREPARED_NOT_ERASED","request_id":str(prepared["request_id"]),
                "manifest_version":prepared["manifest_version"],
                "review_revision":prepared["review_revision"],"historical_revision":prepared["historical_revision"],
                "fence_revision":prepared["fence_revision"],
                "recorded_at":prepared["recorded_at"].isoformat(),"historical_only":True}
            blockers=["DEPLOYMENT_POLICY_NOT_VERIFIED","DEPENDENCY_CLOSURE_INCOMPLETE",
                      "OWNER_ERASURE_CONTRACTS_MISSING","EXTERNAL_COPY_AND_RESTORE_EVIDENCE_MISSING"]
            if not target_current:
                blockers.insert(0,"REQUEST_TARGET_CHANGED_REMEDIATION_REQUIRED")
            if inv.truncated:
                blockers.append("INVENTORY_BOUNDS_REACHED")
            return {"type":"memory_erasure_plan","inventory_version":INVENTORY_VERSION,
                "user_id":str(uid),"instance_id":str(iid),"principal_id":str(authority.principal_id),
                "request":request.model_dump(mode="json"),
                "target":{"current_version":row["version"],"record_status":row["record_status"],
                    "content_state":row["content_state"],
                    "erasure_status":row["erasure_status"],"requested_at":row["requested_at"].isoformat(),
                    "requested_target_current":target_current},
                "review":{"review_revision":review["review_revision"],"blocker":review["blocker"],
                    "policy_reference_present":review["policy_ref"] is not None,
                    "inventory_reference_present":review["inventory_ref"] is not None},
                "observed_at":row["observed_at"].isoformat(),
                "historical_recall_revision":historical["revision"] if historical else None,
                "source_turn_ids":[str(x) for x in inv.params["turns"]],
                "withdrawn_source_turn_ids":withdrawn,"source_candidates":sources,
                "owner_preparation":preparation,
                "source_limit":SOURCE_LIMIT,"group_limit":ROW_LIMIT,"groups":inv.groups,
                "truncated_groups":inv.truncated,"blockers":blockers,
                "unresolved":[{"owner":owner,"review_required":description} for owner,description in _UNRESOLVED],
                "required_approvals":list(_REQUIRED_APPROVALS),
                "read_only":True,"inventory_complete":False,"erasure_authorized":False,
                "erasure_confirmed":False,"propagation_complete":False,"execution_authorized":False,
                "selection_changed":False,"policy_enforced":False,
                "semantics":"PLANNING_SNAPSHOT_ONLY; overlapping groups, not additive; counts are lower bounds if any upstream set is truncated; zero matches never certify absence; no approval digest or deletion"}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("memory erasure inventory unavailable; reload") from exc
