"""ADM-5B fixed, bounded Memory, Conversation and Workflow inspection.

No recall search, inference, state change, actor conversion or general SQL.
Existing owner predicates qualify content; metadata is not authority.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import Field, AwareDatetime, model_validator

from .admin_execution import _read
from .admin_turns import Cursor
from .admin_persona_state import _private, _display_until, check_private_display
from .application_contracts import InspectionContent as C
from .inspection_views import PageCursor
from .model_registry_contracts import Contract
from .private_inspection import _SPECS, _json_fields, _run_steps
from .memory_read_policy import capture_historical_read_fence, require_historical_read_fence
from .affect_lineage import fence_with_expiry
from .conversation_contracts import StaleConversation
from .runtime import PermissionDenied, VersionConflict

PAGE=16
View=Literal["memory","episodes","entities","entity-relations","entity-links","patterns","knowledge",
    "extraction-candidates","model-candidates","recall","recall-feedback",
    "conversation","turns","summaries","summary-jobs","cognitive-jobs",
    "dialogue","dialogue-acts","goals","goal-relationships","goal-evidence",
    "strategies","strategy-selections","tasks","templates","procedures","runs"]
State=Literal["ALL","ACTIVE","HISTORY"]
Scalar=str|bool|None


@dataclass(frozen=True)
class Spec:
    table: str
    id: str
    at: str
    fields: str
    content_scope: C | None = None
    private_fields: tuple[str,...] = ()
    predicate: str | None = None
    active: str | None = None
    related: str | None = None
    alias: str = "r"
    extras: str = ""


def existing(name,*,active=None,related=None,extra_fields="",extras=""):
    p=_SPECS[name]
    return Spec(p.table,p.id,p.at,",".join(p.metadata)+extra_fields,p.content_class,
        p.fields,p.predicate,active,related,p.alias,extras)


# All SQL identifiers/expressions below are developer-owned constants.
SPECS={
    "memory":existing("memory",active="record_status='ACTIVE'",
        extra_fields=",privacy_class,content_state,source_turn_at,created_at",
        extras=""", (SELECT v.event_id FROM memory_revisions v WHERE v.user_id=m.user_id
            AND v.instance_id=m.instance_id AND v.memory_id=m.memory_id AND v.version=m.version) AS revision_event_id,
          (SELECT e.status FROM memory_erasure_requests e WHERE e.user_id=m.user_id
            AND e.instance_id=m.instance_id AND e.memory_id=m.memory_id) AS erasure_request_status"""),
    "episodes":existing("episodes",related="conversation_id",extra_fields=",privacy_class,source_turn_at"),
    "entities":Spec("memory_entities","entity_id","source_turn_at",
        "entity_id,entity_kind,record_status,version,privacy_class,expires_at,source_turn_at,relation_source_conversation_id,relation_source_turn_id",
        C.MEMORY,("name","relation"),"""r.record_status='ACTIVE' AND r.privacy_class='NORMAL'
           AND (r.expires_at IS NULL OR r.expires_at>clock_timestamp())
           AND raw_context_sources_current(r.user_id,r.instance_id,r.relation_source_conversation_id,
                                           ARRAY[r.relation_source_turn_id])""",
        active="record_status='ACTIVE'",
        extras=""", (SELECT v.event_id FROM memory_entity_revisions v WHERE v.user_id=r.user_id
            AND v.instance_id=r.instance_id AND v.entity_id=r.entity_id AND v.version=r.version) AS revision_event_id"""),
    "entity-relations":Spec("memory_entity_relationships","relationship_id","source_turn_at",
        "relationship_id,subject_entity_id,object_entity_id,record_status,version,source_conversation_id,source_turn_id,source_turn_at",
        C.MEMORY,("relation",),"""r.record_status='ACTIVE'
          AND raw_context_sources_current(r.user_id,r.instance_id,r.source_conversation_id,ARRAY[r.source_turn_id])
          AND EXISTS (SELECT 1 FROM memory_entities s JOIN memory_entities o
             ON o.entity_id=r.object_entity_id AND o.user_id=r.user_id AND o.instance_id=r.instance_id
             WHERE s.entity_id=r.subject_entity_id AND s.user_id=r.user_id AND s.instance_id=r.instance_id
               AND s.record_status='ACTIVE' AND s.privacy_class='NORMAL'
               AND (s.expires_at IS NULL OR s.expires_at>clock_timestamp())
               AND o.record_status='ACTIVE' AND o.privacy_class='NORMAL'
               AND (o.expires_at IS NULL OR o.expires_at>clock_timestamp())
               AND raw_context_sources_current(s.user_id,s.instance_id,s.relation_source_conversation_id,ARRAY[s.relation_source_turn_id])
               AND raw_context_sources_current(o.user_id,o.instance_id,o.relation_source_conversation_id,ARRAY[o.relation_source_turn_id]))""",
        active="record_status='ACTIVE'",related="subject_entity_id",
        extras=""", (SELECT v.event_id FROM memory_entity_relationship_revisions v
          WHERE v.user_id=r.user_id AND v.instance_id=r.instance_id AND v.relationship_id=r.relationship_id
          AND v.version=r.version) AS revision_event_id"""),
    # A binding has no timestamp; use its source event timestamp via the
    # specialized bounded metadata page below, not a fabricated date.
    "entity-links":Spec("memory_entity_evidence_links","link_id","recorded_at",
        "link_id,entity_id,memory_id,memory_version,episode_id,source_conversation_id,source_turn_id,source_event_id,event_id,recorded_at",
        related="entity_id"),
    "patterns":Spec("memory_episode_patterns","pattern_id","created_at",
        "pattern_id,operation_id,version,epistemic_status,created_at",C.MEMORY,
        extras=""", NOT EXISTS (SELECT 1 FROM memory_episode_patterns n WHERE n.user_id=r.user_id
          AND n.instance_id=r.instance_id AND n.claim_key=r.claim_key AND n.version>r.version) AS latest_version"""),
    "knowledge":Spec("memory_knowledge_documents","document_id","created_at",
        "document_id,current_version,record_status,privacy_class,expires_at,created_at",C.MEMORY,
        active="record_status='ACTIVE'"),
    "extraction-candidates":Spec("memory_extraction_candidates","candidate_id","created_at",
        "candidate_id,conversation_id,source_turn_id,source_event_id,memory_kind,status,target_memory_id,target_version,created_at,reviewed_at",
        active="status IN ('PENDING','CONFLICT')",related="conversation_id"),
    "model-candidates":Spec("memory_model_candidates","candidate_id","created_at",
        "candidate_id,conversation_id,source_turn_id,source_event_id,memory_kind,status,approved_memory_id,approved_version,created_at,reviewed_at",
        active="status='PENDING_REVIEW'",related="conversation_id"),
    "recall":Spec("memory_recall_observations","response_id","observed_at",
        "response_id,conversation_id,turn_id,route,outcome,clarification_suppressed,observed_at",
        related="conversation_id",extras=", jsonb_array_length(r.evidence_refs) AS recorded_evidence_count"),
    "recall-feedback":Spec("memory_retrieval_feedback","feedback_id","recorded_at",
        "feedback_id,response_id,conversation_id,feedback_turn_id,outcome,passage_ordinal,event_id,recorded_at",
        related="conversation_id"),
    "conversation":Spec("conversations","conversation_id","updated_at",
        "conversation_id,revision,next_sequence,last_input_turn_id,summary_watermark,cognitive_watermark,focus_thread_id,created_at,updated_at"),
    "turns":Spec("conversation_turns","turn_id","created_at",
        "turn_id,conversation_id,sequence,status,created_at,updated_at",C.CONVERSATION,
        predicate="raw_context_sources_current(r.user_id,r.instance_id,r.conversation_id,ARRAY[r.turn_id])",
        related="conversation_id",extras=""", (SELECT q.response_id FROM conversation_responses q
          WHERE q.user_id=r.user_id AND q.instance_id=r.instance_id AND q.turn_id=r.turn_id) AS response_id,
          (SELECT q.delivery_status FROM conversation_responses q WHERE q.user_id=r.user_id
          AND q.instance_id=r.instance_id AND q.turn_id=r.turn_id) AS delivery_status"""),
    "summaries":existing("summaries",related="conversation_id"),
    "summary-jobs":Spec("conversation_summary_jobs","operation_id","created_at",
        "operation_id,conversation_id,expected_generation,admission_attempt,start_sequence,end_sequence,summary_id,created_at",
        related="conversation_id",
        extras=""", (SELECT o.status FROM operations o WHERE o.operation_id=r.operation_id
          AND o.user_id=r.user_id AND o.instance_id=r.instance_id) AS operation_status"""),
    "cognitive-jobs":Spec("cognitive_jobs","operation_id","created_at",
        "operation_id,conversation_id,expected_generation,admission_attempt,start_sequence,end_sequence,committed_at,created_at",
        related="conversation_id",
        extras=""", (SELECT o.status FROM operations o WHERE o.operation_id=r.operation_id
          AND o.user_id=r.user_id AND o.instance_id=r.instance_id) AS operation_status"""),
    "dialogue":existing("dialogue",active="resolution_status='OPEN'",related="conversation_id"),
    "dialogue-acts":existing("dialogue-acts",active="status='PENDING'",related="thread_id",
        extra_fields=",resolution_kind"),
    "goals":Spec("goal_records","goal_id","updated_at",
        "goal_id,parent_goal_id,depth,status,version,horizon,target_at,evaluation_start_at,evaluation_end_at,creation_authority,source_conversation_id,source_turn_id,created_event_id,admin_approval_id,created_at,updated_at",
        C.WORKFLOW,active="status='ACTIVE'",related="parent_goal_id",
        extras=""", (SELECT s.strategy_id FROM goal_strategy_selections s WHERE s.user_id=r.user_id
          AND s.instance_id=r.instance_id AND s.goal_id=r.goal_id ORDER BY s.goal_version DESC LIMIT 1) AS recorded_selected_strategy_id,
          (SELECT s.selection_id FROM goal_strategy_selections s WHERE s.user_id=r.user_id
          AND s.instance_id=r.instance_id AND s.goal_id=r.goal_id ORDER BY s.goal_version DESC LIMIT 1) AS recorded_selection_id,
          CASE WHEN r.parent_goal_id IS NULL THEN NULL ELSE EXISTS(SELECT 1 FROM goal_records p
          WHERE p.user_id=r.user_id AND p.instance_id=r.instance_id AND p.goal_id=r.parent_goal_id) END AS parent_present"""),
    "goal-relationships":Spec("goal_relationships","relationship_id","updated_at",
        "relationship_id,goal_id,other_goal_id,relationship_kind,status,version,event_id,updated_at",related="goal_id"),
    "goal-evidence":Spec("goal_evidence","evidence_id","recorded_at",
        "evidence_id,goal_id,goal_version,classification_status,epistemic_status,source_turn_id,event_id,recorded_at",
        predicate="goal_evidence_current(r.user_id,r.instance_id,r.goal_id,ARRAY[r.evidence_id])",related="goal_id"),
    "strategies":existing("strategies",related="goal_id",extra_fields=",source_conversation_id,source_turn_id",
        extras=""", EXISTS(SELECT 1 FROM goal_strategy_selections x WHERE x.user_id=s.user_id AND x.instance_id=s.instance_id
        AND x.goal_id=s.goal_id AND x.strategy_id=s.strategy_id AND x.goal_version=(SELECT max(y.goal_version)
        FROM goal_strategy_selections y WHERE y.user_id=s.user_id AND y.instance_id=s.instance_id AND y.goal_id=s.goal_id)) AS recorded_selected"""),
    "strategy-selections":Spec("goal_strategy_selections","selection_id","recorded_at",
        "selection_id,goal_id,strategy_id,goal_version,source_conversation_id,source_turn_id,event_id,recorded_at",related="goal_id",
        extras=""", NOT EXISTS(SELECT 1 FROM goal_strategy_selections n WHERE n.user_id=r.user_id
        AND n.instance_id=r.instance_id AND n.goal_id=r.goal_id AND n.goal_version>r.goal_version) AS latest_selection"""),
    "tasks":existing("tasks",related="goal_id",extra_fields=",suspended,exclusive_only,run_after_task_id"),
    "templates":Spec("procedure_templates","template_id","updated_at",
        "template_id,current_version,approved,created_at,updated_at"),
    "procedures":Spec("personalized_procedures","variant_id","updated_at",
        "variant_id,template_id,goal_id,strategy_id,current_revision,suitability_status,created_event_id,updated_at",
        predicate="workflow_variant_current(r.user_id,r.instance_id,r.variant_id,r.current_revision)",
        related="goal_id",
        extras=""", (SELECT v.template_version FROM personalized_procedure_revisions v
          WHERE v.user_id=r.user_id AND v.instance_id=r.instance_id AND v.variant_id=r.variant_id
          AND v.revision=r.current_revision) AS pinned_template_version,
          (SELECT v.event_id FROM personalized_procedure_revisions v WHERE v.user_id=r.user_id
          AND v.instance_id=r.instance_id AND v.variant_id=r.variant_id AND v.revision=r.current_revision) AS revision_event_id,
          (SELECT t.current_version FROM procedure_templates t WHERE t.template_id=r.template_id
          AND t.persona_id=r.persona_id) AS template_head_version"""),
    "runs":Spec("procedure_runs","run_id","updated_at",
        "run_id,template_id,template_version,variant_id,variant_revision,task_id,status,version,created_event_id,source_turn_id,approval_turn_id,created_at,updated_at",
        predicate="workflow_run_current(r.user_id,r.instance_id,r.run_id)",related="task_id",
        extras=""", (SELECT t.current_version FROM procedure_templates t WHERE t.template_id=r.template_id
          AND t.persona_id=r.persona_id) AS template_head_version,
          (SELECT v.current_revision FROM personalized_procedures v WHERE v.variant_id=r.variant_id
          AND v.user_id=r.user_id AND v.instance_id=r.instance_id) AS variant_head_revision"""),
}


class BrowseRequest(Contract):
    view: View
    before: Cursor | None = None
    memory_kind: Literal["FACT","PREFERENCE","PERSONAL_MEANING"] | None = None
    state: State = "ALL"
    related_id: UUID | None = None

    @model_validator(mode="after")
    def supported_filters(self):
        spec=SPECS[self.view]
        if ((self.memory_kind is not None and self.view!="memory")
            or (self.state!="ALL" and spec.active is None)
            or (self.related_id is not None and spec.related is None)):
            raise ValueError("unsupported fixed filter")
        if self.before:
            PageCursor(self.before.at,self.before.id)
        return self


class Row(Contract):
    id: UUID
    at: datetime
    metadata: dict[str,Scalar]
    source_status: Literal["ELIGIBLE","WITHHELD","NOT_CHECKED"]
    content: dict[str,Scalar] | None = None
    content_truncated: bool = False


class BrowsePage(Contract):
    instance_id: UUID
    observed_at: datetime
    view: View
    records: list[Row] = Field(max_length=16)
    next_before: Cursor | None
    truncated: bool
    content_scope: Literal["MEMORY","CONVERSATION","WORKFLOW"] | None = None
    evidence_revision: str | None = None
    display_until: datetime | None = None


def scalars(row):
    # No arbitrary payloads, arrays, nested values, or JS-unsafe numbers.
    result={}
    for k,v in row.items():
        if v is None or type(v) in (str,bool):
            result[k]=v
        elif type(v) in (int,float,Decimal,UUID):
            result[k]=str(v)
        elif type(v) is datetime:
            result[k]=v.isoformat()
        else:
            raise ValueError("unexpected projection scalar")
    return result


def _dialogue_policy(spec):
    table="current_dialogue_threads" if spec.table=="dialogue_threads" else "current_dialogue_acts"
    a=spec.alias
    where=f"v.user_id={a}.user_id AND v.instance_id={a}.instance_id AND v.{spec.id}={a}.{spec.id}"
    return (f"EXISTS(SELECT 1 FROM {table} v WHERE {where})",
            f"(SELECT {_json_fields('v',spec.private_fields)} FROM {table} v WHERE {where})")


def _page_rows(cur,identity,request,*,private=False):
    spec=SPECS[request.view]
    a=spec.alias
    params=[identity.user_id,identity.instance_id]
    source=spec.table
    where="user_id=%s AND instance_id=%s"
    if request.view=="templates":
        # Shared templates are persona-global by design. Only the exact
        # inspected instance's persona and approved template metadata;
        # never publisher identity, source turn, review note or definition.
        where="persona_id=(SELECT persona_id FROM persona_instances WHERE user_id=%s AND id=%s) AND approved"
    elif request.view=="entity-links":
        source="""(SELECT l.link_id,l.user_id,l.instance_id,l.entity_id,l.memory_id,l.memory_version,l.episode_id,
            l.source_conversation_id,l.source_turn_id,l.source_event_id,l.event_id,e.recorded_at FROM memory_entity_evidence_links l JOIN events e
            ON e.event_id=l.event_id AND e.user_id=l.user_id AND e.instance_id=l.instance_id) links"""
    if request.memory_kind is not None:
        where+=" AND memory_kind=%s";params.append(request.memory_kind)
    if request.state!="ALL":
        where+=" AND ("+spec.active+")" if request.state=="ACTIVE" else " AND NOT ("+spec.active+")"
    if request.related_id is not None:
        if request.view=="entity-relations":
            where+=" AND (subject_entity_id=%s OR object_entity_id=%s)"
            params.extend((request.related_id,request.related_id))
        elif request.view=="goal-relationships":
            where+=" AND (goal_id=%s OR other_goal_id=%s)"
            params.extend((request.related_id,request.related_id))
        else:
            where+=" AND "+spec.related+"=%s";params.append(request.related_id)
    if request.before:
        where+=f" AND ({spec.at},{spec.id})<(%s,%s)"
        params.extend((request.before.at,request.before.id))
    predicate=spec.predicate
    content="NULL::jsonb"
    if request.view in ("dialogue","dialogue-acts"):
        predicate,dialogue_content=_dialogue_policy(spec)
        if private:
            content=dialogue_content
    elif private and spec.private_fields:
        content=f"CASE WHEN {predicate} THEN {_json_fields(a,spec.private_fields)} END"
    # Predicate and fixed content expression use the exact same candidate
    # page, independent of source eligibility; do not fill withheld slots.
    projection=",".join(f"{a}.{k}" for k in spec.fields.split(","))
    cur.execute(f"""WITH candidates AS MATERIALIZED (
        SELECT * FROM {source} WHERE {where}
        ORDER BY {spec.at} DESC,{spec.id} DESC LIMIT {PAGE+1})
        SELECT {projection}{spec.extras},({predicate or 'NULL::boolean'}) AS qualified,
               {content} AS private_content
        FROM candidates {a} ORDER BY {a}.{spec.at} DESC,{a}.{spec.id} DESC""",params)
    return cur.fetchall()


def _knowledge(cur,scope,document_id,version,private):
    # Exact current document version and first retained passage, not a
    # search. Same source, expiry, integrity and privacy checks as owner.
    content="""CASE WHEN q.qualified THEN jsonb_build_object('title',q.title,
                'source_kind',q.source_kind,'passage',q.passage_text) END""" if private else "NULL::jsonb"
    cur.execute(f"""WITH q AS MATERIALIZED (
        SELECT v.evidence_turn_id,v.approval_turn_id,v.source_conversation_id,v.event_id,v.recorded_at,
           v.source_kind,v.expires_at AS version_expires_at,v.title,p.position,p.start_offset,p.end_offset,p.passage_text,
           (d.record_status='ACTIVE' AND d.privacy_class='NORMAL' AND v.privacy_class='NORMAL'
              AND (d.expires_at IS NULL OR d.expires_at>clock_timestamp())
              AND (v.expires_at IS NULL OR v.expires_at>clock_timestamp())
              AND workflow_source_current(v.user_id,v.instance_id,v.source_conversation_id,v.evidence_turn_id,v.approval_turn_id)
              AND p.position IS NOT NULL AND p.passage_text=substring(v.content FROM p.start_offset+1 FOR p.end_offset-p.start_offset)
              AND v.content_sha256=encode(sha256(convert_to(v.content,'UTF8')),'hex')) AS qualified
        FROM memory_knowledge_documents d JOIN memory_knowledge_versions v ON v.document_id=d.document_id
          AND v.user_id=d.user_id AND v.instance_id=d.instance_id AND v.version=d.current_version
        LEFT JOIN LATERAL (SELECT position,start_offset,end_offset,passage_text FROM memory_knowledge_passages p
          WHERE p.user_id=v.user_id AND p.instance_id=v.instance_id AND p.document_id=v.document_id
            AND p.version=v.version ORDER BY position LIMIT 1) p ON true
        WHERE d.user_id=%s AND d.instance_id=%s AND d.document_id=%s AND d.current_version=%s)
        SELECT q.evidence_turn_id,q.approval_turn_id,q.source_conversation_id,q.event_id,q.recorded_at,
          q.source_kind,q.version_expires_at,q.position,q.start_offset,q.end_offset,q.qualified,{content} AS private_content
        FROM q""",(*scope,document_id,version))
    return cur.fetchone()


def _enrich(cur,identity,request,row,private):
    scope=(identity.user_id,identity.instance_id)
    view=request.view
    expiry=None
    truncated=False
    if view=="knowledge":
        q=_knowledge(cur,scope,row["document_id"],row["current_version"],private)
        if q:
            row.update(q)
            if q["qualified"]:
                expiry=q["version_expires_at"]
            if q["private_content"] is not None:
                truncated=True # intentionally one bounded excerpt, never full document
        else:
            row["qualified"]=False
    elif view=="patterns":
        # Owner validates all dependencies and sensitivity even for an
        # exact pattern. Only with MEMORY consent do we read its text.
        if private:
            from .meta_episodic import _read_patterns
            hits=_read_patterns(cur,*scope,None,1,pattern_id=row["pattern_id"])
            row["qualified"]=bool(hits)
            if hits:
                hit=hits[0]
                row["private_content"]={"topic":hit.topic,"hypothesis":hit.hypothesis,
                    "supporting_episode_ids":", ".join(str(x.episode_id) for x in hit.supporting),
                    "counter_episode_ids":", ".join(str(x.episode_id) for x in hit.counter)}
        # Metadata only: exact stored evidence count, not proof of eligibility.
        cur.execute("""SELECT count(*) FILTER(WHERE role='SUPPORT') AS support_count,
            count(*) FILTER(WHERE role='COUNTER') AS counter_count FROM memory_episode_pattern_evidence
            WHERE user_id=%s AND instance_id=%s AND pattern_id=%s""",(*scope,row["pattern_id"]))
        row.update(cur.fetchone())
    elif view=="goals" and private:
        # Same owner criteria as F2b's _goal_page. No model evaluation.
        from .goal_outcome import _goal_source_current
        from .goal_alignment import goal_alignment
        cur.execute("""SELECT * FROM goal_records WHERE user_id=%s AND instance_id=%s
            AND goal_id=%s AND version=%s""",(*scope,row["goal_id"],row["version"]))
        goal=cur.fetchone()
        if goal is None:
            raise PermissionDenied("goal revision changed")
        allowed=(_goal_source_current(cur,goal) if goal["creation_authority"]=="USER_APPROVED" else
            goal_alignment(cur,*scope,goal["goal_id"])[0]=="ELIGIBLE")
        row["qualified"]=bool(allowed)
        if allowed:
            row["private_content"]={k:goal[k] for k in ("title","desired_outcome","success_criterion")}
    elif view=="strategy-selections":
        # Reuse the owner's exact selection and source checks, not a
        # recomputation of strategy suitability or an execution decision.
        from .strategy_effectiveness import _selection_current
        cur.execute("""SELECT * FROM goal_strategy_selections WHERE user_id=%s AND instance_id=%s
            AND selection_id=%s""",(*scope,row["selection_id"]))
        selection=cur.fetchone()
        cur.execute("""SELECT * FROM goal_records WHERE user_id=%s AND instance_id=%s
            AND goal_id=%s""",(*scope,row["goal_id"]))
        goal=cur.fetchone()
        row["qualified"]=bool(goal and selection and _selection_current(cur,goal,selection))
    elif view=="turns" and private:
        # F2b requires source-qualified input and independently eligible,
        # acknowledged response. Reuse its exact fixed page by selecting
        # the same row with the owner's predicates, never raw history.
        cur.execute("""SELECT CASE WHEN raw_context_sources_current(t.user_id,t.instance_id,t.conversation_id,ARRAY[t.turn_id])
                THEN t.input_text END AS input_text,
            CASE WHEN raw_context_sources_current(t.user_id,t.instance_id,t.conversation_id,ARRAY[t.turn_id])
                 AND r.delivery_status='DELIVERED' AND NOT r.knowledge_excerpt
                 AND response_lineage_current(r.response_id,t.user_id,t.instance_id)
                 AND NOT EXISTS(SELECT 1 FROM conversation_response_raw_lineage raw WHERE raw.response_id=r.response_id
                   AND raw.user_id=t.user_id AND raw.instance_id=t.instance_id AND NOT raw.reusable)
                THEN r.response_text END AS delivered_response,
            r.response_id,r.delivery_status,l.next_expiry
            FROM conversation_turns t LEFT JOIN conversation_responses r ON r.turn_id=t.turn_id
              AND r.user_id=t.user_id AND r.instance_id=t.instance_id
            LEFT JOIN conversation_response_lineage l ON l.response_id=r.response_id
              AND l.user_id=r.user_id AND l.instance_id=r.instance_id
            WHERE t.user_id=%s AND t.instance_id=%s AND t.turn_id=%s""",(*scope,row["turn_id"]))
        text=cur.fetchone()
        if text is not None:
            row["response_id"]=text["response_id"];row["delivery_status"]=text["delivery_status"]
            row["qualified"]=text["input_text"] is not None
            if row["qualified"]:
                values={k:text[k] for k in ("input_text","delivered_response")}
                truncated=any(v is not None and len(v)>2000 for v in values.values())
                row["private_content"]={k:v[:2000] if v is not None else None for k,v in values.items()}
                if text["delivered_response"] is not None:
                    expiry=text["next_expiry"]
    return expiry,truncated


def _browse(cur,identity,request,now,*,private=False,fence=None):
    spec=SPECS[request.view]
    raw=_page_rows(cur,identity,request,private=private)
    rows=[]
    for r in raw[:PAGE]:
        expires,truncated=_enrich(cur,identity,request,r,private)
        if fence is not None and expires is not None:
            fence=fence_with_expiry(fence,expires)
        qualified=r.pop("qualified")
        content=r.pop("private_content")
        # No private values on metadata projections, even if a future
        # helper accidentally returns them.
        rows.append(Row(id=r[spec.id],at=r[spec.at],metadata=scalars(r),
            source_status="NOT_CHECKED" if qualified is None else "ELIGIBLE" if qualified else "WITHHELD",
            content=scalars(content) if private and content is not None else None,
            content_truncated=private and truncated))
    page=BrowsePage(instance_id=identity.instance_id,observed_at=now,view=request.view,records=rows,
        next_before=Cursor(at=raw[PAGE-1][spec.at],id=raw[PAGE-1][spec.id]) if len(raw)>PAGE else None,
        truncated=len(raw)>PAGE,
        content_scope=spec.content_scope.value if private else None,
        evidence_revision=str(fence.revision) if fence is not None else None,
        display_until=_display_until(fence,now) if private else None)
    return page,fence


def _fenced(connection,token,instance_id,project):
    def query(cur,identity,now):
        scope=(identity.user_id,identity.instance_id)
        try:
            fence=capture_historical_read_fence(cur,*scope)
            value,fence=project(cur,identity,fence,now)
            require_historical_read_fence(cur,*scope,fence)
            return value
        except (StaleConversation,VersionConflict):
            raise PermissionDenied("inspection evidence changed") from None
    return _read(connection,token,instance_id,query)


def read_page(connection,token,instance_id,request:BrowseRequest):
    return _fenced(connection,token,instance_id,
        lambda cur,identity,fence,now:_browse(cur,identity,request,now,fence=fence))


def read_private_page(connection,token,instance_id,request:BrowseRequest):
    scope=SPECS[request.view].content_scope
    if scope is None:
        raise ValueError("private content unavailable for this view")
    return _private(connection,token,instance_id,scope,
        lambda cur,identity,fence,now:_browse(cur,identity,request,now,private=True,fence=fence))


class ArchiveAccessRequest(Contract):
    domain: Literal["MEMORY","CONVERSATION","WORKFLOW"]
    evidence_revision: str = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")
    display_until: AwareDatetime


def check_archive_access(connection,token,instance_id,request:ArchiveAccessRequest):
    return check_private_display(connection,token,instance_id,request)


class RunRequest(Contract):
    run_id: UUID


class Step(Contract):
    position: int
    executor: str
    status: str
    version: str
    last_step_event_id: UUID | None
    evidence_current: bool
    independently_verified: bool
    content: dict[str,Scalar] | None


class RunDetail(Contract):
    instance_id: UUID
    observed_at: datetime
    run: dict[str,Scalar]
    branch_state: str
    steps: list[Step] = Field(max_length=20)
    truncated: bool
    step_events: list[dict[str,Scalar]] = Field(max_length=32)
    events_truncated: bool
    alignment_checks: list[dict[str,Scalar]] = Field(max_length=16)
    alignment_truncated: bool
    execution_authorized: Literal[False] = False
    content_scope: Literal["WORKFLOW"] | None = None
    evidence_revision: str
    display_until: datetime | None = None


def _run_detail(cur,identity,request,fence,now,private):
    scope=(identity.user_id,identity.instance_id)
    value=_run_steps(cur,identity,request.run_id,include_content=private)
    cur.execute("""SELECT e.step_event_id,s.position,e.run_version,e.step_version,e.kind,e.old_status,e.new_status,
        e.source_turn_id,e.approval_turn_id,e.event_id,e.recorded_at
        FROM procedure_run_step_events e JOIN procedure_run_steps s ON s.user_id=e.user_id AND s.instance_id=e.instance_id
          AND s.run_id=e.run_id AND s.step_id=e.step_id
        WHERE e.user_id=%s AND e.instance_id=%s AND e.run_id=%s ORDER BY e.run_version DESC LIMIT 33""",
        (*scope,request.run_id))
    events=cur.fetchall()
    cur.execute("""SELECT background_epoch,task_id,task_version,procedure_run_version,decision,reason,verified_at
        FROM background_alignment_task_checks WHERE user_id=%s AND instance_id=%s AND procedure_run_id=%s
        ORDER BY background_epoch DESC,task_id LIMIT 17""",(*scope,request.run_id))
    checks=cur.fetchall()
    return RunDetail(instance_id=identity.instance_id,observed_at=now,run=scalars(value["run"]),
        branch_state=value["branch_state"],steps=[Step(**{**s,"version":str(s["version"]),
        "content":scalars(s["content"]) if private and s["content"] is not None else None}) for s in value["steps"]],
        truncated=value["truncated"],step_events=[scalars(r) for r in events[:32]],events_truncated=len(events)>32,
        alignment_checks=[scalars(r) for r in checks[:16]],alignment_truncated=len(checks)>16,
        content_scope="WORKFLOW" if private else None,evidence_revision=str(fence.revision),
        display_until=_display_until(fence,now) if private else None),fence


def read_run(connection,token,instance_id,request:RunRequest):
    return _fenced(connection,token,instance_id,lambda cur,identity,fence,now:
        _run_detail(cur,identity,request,fence,now,False))


def read_private_run(connection,token,instance_id,request:RunRequest):
    return _private(connection,token,instance_id,C.WORKFLOW,lambda cur,identity,fence,now:
        _run_detail(cur,identity,request,fence,now,True))


class GoalRequest(Contract):
    goal_id: UUID


class GoalDetail(Contract):
    instance_id: UUID
    observed_at: datetime
    goal: dict[str,Scalar]
    direct_origin_current: bool | None
    alignment_decision: str
    alignment_reason: str
    alignment_versions: dict[str,str]
    recorded_assessments: list[dict[str,Scalar]] = Field(max_length=20)
    assessments_truncated: bool
    latest_recorded_closure: dict[str,Scalar] | None
    effective_achievement: bool
    achievement_status: str
    lifecycle: dict[str,Scalar]
    latest_effective_assessment: dict[str,Scalar] | None
    evidence_revision: str
    execution_authorized: Literal[False] = False


def read_goal(connection,token,instance_id,request:GoalRequest):
    from .subsystem_inspection import inspect_goal_status
    p=inspect_goal_status(connection,token,instance_id,request.goal_id,live_bound_consent=True)
    return GoalDetail(instance_id=instance_id,observed_at=p["observed_at"],goal=scalars(p["goal"]),
        direct_origin_current=p["direct_origin_current"],alignment_decision=p["alignment"]["decision"],
        alignment_reason=p["alignment"]["reason"],alignment_versions={
            str(k):str(v) for k,v in p["alignment"]["versions"].items()},
        recorded_assessments=[scalars(r) for r in p["recorded_assessments"]],
        assessments_truncated=p["assessments_truncated"],
        latest_recorded_closure=scalars(p["latest_recorded_closure"]) if p["latest_recorded_closure"] else None,
        effective_achievement=p["effective_achievement"],achievement_status=p["achievement_status"],
        lifecycle=scalars(p["lifecycle"]),latest_effective_assessment=scalars(p["latest_effective_assessment"])
            if p["latest_effective_assessment"] else None,evidence_revision=str(p["evidence_revision"]))


class VersionsRequest(Contract):
    kind: Literal["TEMPLATE","VARIANT"]
    target_id: UUID
    before: str | None = Field(default=None,pattern=r"^[1-9][0-9]{0,9}$")

    @model_validator(mode="after")
    def version_bound(self):
        if self.before is not None and int(self.before)>2**31-1:
            raise ValueError("version out of bounds")
        return self


class VersionsPage(Contract):
    instance_id: UUID
    observed_at: datetime
    kind: Literal["TEMPLATE","VARIANT"]
    target_id: UUID
    current_version: str
    records: list[dict[str,Scalar]] = Field(max_length=16)
    next_before: str | None
    truncated: bool


def read_versions(connection,token,instance_id,request:VersionsRequest):
    def query(cur,identity,now):
        scope=(identity.user_id,identity.instance_id)
        before=int(request.before) if request.before is not None else None
        if request.kind=="TEMPLATE":
            # Never include the publisher or their private source evidence,
            # even if the inspected user happens to be the publisher.
            cur.execute("""SELECT template_id,current_version,persona_id FROM procedure_templates
                WHERE template_id=%s AND approved AND persona_id=(SELECT persona_id FROM persona_instances
                    WHERE user_id=%s AND id=%s)""",(request.target_id,*scope))
            head=cur.fetchone()
            if head is None:
                raise PermissionDenied("template unavailable")
            cur.execute("""SELECT version,schema_version,published_at FROM procedure_template_versions
                WHERE template_id=%s AND persona_id=%s AND (%s::integer IS NULL OR version<%s)
                ORDER BY version DESC LIMIT 17""",(request.target_id,head["persona_id"],before,before))
            key="version";current=head["current_version"]
        else:
            cur.execute("""SELECT current_revision FROM personalized_procedures
                WHERE user_id=%s AND instance_id=%s AND variant_id=%s""",(*scope,request.target_id))
            head=cur.fetchone()
            if head is None:
                raise PermissionDenied("variant unavailable")
            cur.execute("""SELECT revision,template_version,event_id,source_turn_id,approval_turn_id,created_at,
                    workflow_variant_current(user_id,instance_id,variant_id,revision) AS evidence_current
                FROM personalized_procedure_revisions
                WHERE user_id=%s AND instance_id=%s AND variant_id=%s
                    AND (%s::integer IS NULL OR revision<%s)
                ORDER BY revision DESC LIMIT 17""",(*scope,request.target_id,before,before))
            key="revision";current=head["current_revision"]
        rows=cur.fetchall()
        return VersionsPage(instance_id=identity.instance_id,observed_at=now,kind=request.kind,
            target_id=request.target_id,current_version=str(current),
            records=[scalars(r) for r in rows[:PAGE]],
            next_before=str(rows[PAGE-1][key]) if len(rows)>PAGE else None,truncated=len(rows)>PAGE)
    return _fenced(connection,token,instance_id,lambda cur,identity,fence,now:(query(cur,identity,now),fence))
