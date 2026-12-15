"""ADM-5A: scoped persona state and observed history, without new owner writes.

Private projections reuse F2b's current source policies and historical fence.
A stored head is not a time series; absent historical values remain unknown.
"""
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import Field, AwareDatetime

from .admin_execution import _read, number
from .admin_turns import Cursor
from .application_contracts import InspectionContent
from .inspection import InspectionAction, _authorized_read
from .inspection_views import PageCursor, _page, _VIEWS
from .model_registry_contracts import Contract
from .private_inspection import _emotion, _relationship, _fixed_page, _SPECS
from .affect_lineage import current_sources, projection_current, fence_with_expiry
from .memory_read_policy import capture_historical_read_fence, require_historical_read_fence
from .conversation_contracts import StaleConversation
from .runtime import PermissionDenied, VersionConflict

PAGE=32
PRIVATE_PAGE=16
View=Literal["AFFECT","RELATIONSHIP","COGNITION"]


class Head(Contract):
    version: str
    updated_at: datetime
    source_at: datetime | None
    evidence_revision: str | None
    evidence_next_expiry: datetime | None


class Reflection(Contract):
    reflection_id: UUID
    operation_id: UUID
    conversation_id: UUID
    evidence_turn_id: UUID
    related_reflection_id: UUID | None
    kind: str
    review_status: str
    review_version: str
    processed_through_sequence: str
    created_at: datetime


class ReflectionRequest(Contract):
    before: Cursor | None = None


class ReflectionPage(Contract):
    instance_id: UUID
    observed_at: datetime
    records: list[Reflection] = Field(max_length=32)
    next_before: Cursor | None
    truncated: bool


def read_reflections(connection,token,instance_id,request:ReflectionRequest):
    def query(cur,identity,now):
        before=PageCursor(request.before.at,request.before.id) if request.before else None
        page=_page(cur,_VIEWS["thoughts"],identity,PAGE,before)
        return ReflectionPage(instance_id=identity.instance_id,observed_at=now,
            records=[Reflection(**{**r,"review_version":str(r["review_version"]),
                "processed_through_sequence":str(r["processed_through_sequence"])}) for r in page["records"]],
            next_before=Cursor(at=page["next_before"].at,id=page["next_before"].id) if page["next_before"] else None,
            truncated=page["truncated"])
    return _read(connection,token,instance_id,query)


class ChangeRow(Contract):
    event_id: UUID
    domain: View
    event_type: str
    recorded_at: datetime
    stream_sequence: str
    evidence_event_id: UUID | None
    previous_event_id: UUID | None
    source_turn_id: UUID | None
    object_id: UUID | None
    previous_version: str | None
    current_version: str | None
    previous_status: str | None
    current_status: str | None


class HistoryRequest(Contract):
    domain: View
    before: Cursor | None = None


class HistoryPage(Contract):
    instance_id: UUID
    observed_at: datetime
    domain: View
    stored_head: Head | None
    records: list[ChangeRow] = Field(max_length=32)
    next_before: Cursor | None
    truncated: bool


# Fixed owner event vocabulary. No arbitrary payload, source quote, affect
# label, preference text or reflection content on metadata endpoints.
EVENTS={
    "AFFECT":("emotion.appraisal.recorded.v1","emotion.contextual_reappraisal.recorded.v1",
              "emotion.affect.admin.dismissed.v1"),
    "RELATIONSHIP":("relationship.interaction.recorded.v1","relationship.preference.changed.v1"),
    "COGNITION":("cognition.range.reflected.v1","cognition.reflection.admin.rejected.v1"),
}


def read_history(connection,token,instance_id,request:HistoryRequest):
    def query(cur,identity,now):
        uid,iid=identity.user_id,identity.instance_id
        domain=request.domain
        head=None
        if domain!="COGNITION":
            table,at=(("persona_emotion_state","last_source_at") if domain=="AFFECT" else
                      ("relationship_state","last_interaction_at"))
            cur.execute(f"""SELECT version,updated_at,{at} AS source_at,evidence_revision,evidence_next_expiry
                FROM {table} WHERE user_id=%s AND instance_id=%s""",(uid,iid))
            r=cur.fetchone()
            if r:
                head=Head(**{**r,"version":str(r["version"]),"evidence_revision":number(r["evidence_revision"])})
        before=PageCursor(request.before.at,request.before.id) if request.before else None
        # The remediation receipt stores exact old/new owner revisions.
        # For preferences join the exact predecessor of the same scoped
        # slot, but project status/version only (never withdrawn text).
        cur.execute("""WITH candidates AS MATERIALIZED (
            SELECT e.event_id,e.event_type,e.recorded_at,e.stream_sequence,e.causation_id,e.user_id,e.instance_id,
                e.payload->>'operation_id' AS operation_ref,e.payload->>'comparison_id' AS comparison_ref
            FROM events e WHERE e.user_id=%s AND e.instance_id=%s
              AND (e.event_type=ANY(%s::text[]) OR (e.event_type='memory.owner.remediation.recorded.v1'
                AND EXISTS (SELECT 1 FROM memory_owner_remediation_receipts m
                    WHERE m.user_id=e.user_id AND m.instance_id=e.instance_id
                      AND m.event_id=e.event_id AND m.owner=%s)))
              AND (%s::timestamptz IS NULL OR (e.recorded_at,e.event_id)<(%s,%s))
            ORDER BY e.recorded_at DESC,e.event_id DESC LIMIT 33
        )
        SELECT c.event_id,c.event_type,c.recorded_at,c.stream_sequence,
            coalesce(a.source_event_id,o.source_event_id,da.source_event_id,c.causation_id) AS evidence_event_id,
            coalesce(prior.event_id,pa.event_id) AS previous_event_id,
            coalesce(a.source_turn_id,o.source_turn_id,p.source_turn_id,da.source_turn_id,rf.evidence_turn_id,cmp.outcome_turn_id) AS source_turn_id,
            coalesce(a.appraisal_id,o.observation_id,d.appraisal_id,r.reflection_id,m.object_id,j.operation_id,cmp.comparison_id) AS object_id,
            coalesce(prior.version,pa.state_version,m.previous_version,aa.expected_version) AS previous_version,
            coalesce(a.state_version,p.version,r.review_version,m.final_version,aa.result_version) AS current_version,
            prior.status AS previous_status,
            coalesce(p.status,CASE WHEN a.applied THEN 'APPLIED' WHEN a.appraisal_id IS NOT NULL THEN 'NOT_APPLIED' END,
                CASE WHEN r.reflection_id IS NOT NULL THEN 'REJECTED' END,
                CASE WHEN d.appraisal_id IS NOT NULL THEN 'DISMISSED' END,m.outcome) AS current_status
        FROM candidates c
        LEFT JOIN emotion_appraisals a ON a.event_id=c.event_id AND a.user_id=%s AND a.instance_id=%s
        LEFT JOIN LATERAL (
            SELECT event_id,state_version FROM emotion_appraisals previous
            WHERE a.applied AND previous.applied AND previous.user_id=a.user_id AND previous.instance_id=a.instance_id
                AND previous.state_version=a.state_version-1
            ORDER BY previous.created_at DESC,previous.appraisal_id DESC LIMIT 1
        ) pa ON true
        LEFT JOIN relationship_observations o ON o.event_id=c.event_id AND o.user_id=%s AND o.instance_id=%s
        LEFT JOIN relationship_preference_revisions p ON p.event_id=c.event_id AND p.user_id=%s AND p.instance_id=%s
        LEFT JOIN relationship_preference_revisions prior ON prior.user_id=p.user_id AND prior.instance_id=p.instance_id
            AND prior.preference_key=p.preference_key AND prior.scope_key=p.scope_key AND prior.version=p.version-1
        LEFT JOIN emotion_admin_dismissals d ON d.event_id=c.event_id AND d.user_id=%s AND d.instance_id=%s
        LEFT JOIN cognitive_admin_rejections r ON r.event_id=c.event_id AND r.user_id=%s AND r.instance_id=%s
        LEFT JOIN memory_owner_remediation_receipts m ON m.event_id=c.event_id AND m.user_id=%s AND m.instance_id=%s
        LEFT JOIN operational_admin_approvals aa ON aa.event_id=c.event_id AND aa.user_id=%s AND aa.instance_id=%s
            AND aa.action IN ('DISMISS_AFFECT','REJECT_REFLECTION')
        LEFT JOIN emotion_appraisals da ON da.appraisal_id=d.appraisal_id AND da.user_id=d.user_id AND da.instance_id=d.instance_id
        LEFT JOIN cognitive_reflections rf ON rf.reflection_id=r.reflection_id AND rf.user_id=r.user_id AND rf.instance_id=r.instance_id
        LEFT JOIN cognitive_jobs j ON c.event_type='cognition.range.reflected.v1' AND j.operation_id::text=c.operation_ref
            AND j.user_id=c.user_id AND j.instance_id=c.instance_id
        LEFT JOIN cognitive_expectation_comparisons cmp ON c.event_type='emotion.contextual_reappraisal.recorded.v1'
            AND cmp.comparison_id::text=c.comparison_ref AND cmp.user_id=c.user_id AND cmp.instance_id=c.instance_id
        ORDER BY c.recorded_at DESC,c.event_id DESC""",
        (uid,iid,list(EVENTS[domain]),"EMOTION" if domain=="AFFECT" else domain,
         before.at if before else None,before.at if before else None,before.id if before else None,
         *((uid,iid)*7)))
        rows=cur.fetchall()
        return HistoryPage(instance_id=iid,observed_at=now,domain=domain,stored_head=head,
            records=[ChangeRow(domain=domain,**{**r,"stream_sequence":str(r["stream_sequence"]),
                "previous_version":number(r["previous_version"]),"current_version":number(r["current_version"])})
                for r in rows[:PAGE]],
            next_before=Cursor(at=rows[PAGE-1]["recorded_at"],id=rows[PAGE-1]["event_id"]) if len(rows)>PAGE else None,
            truncated=len(rows)>PAGE)
    return _read(connection,token,instance_id,query)


class Mood(Contract):
    valence: float = Field(ge=-1,le=1)
    arousal: float = Field(ge=0,le=1)
    engagement: float = Field(ge=0,le=1)


class MoodSample(Contract):
    version: str
    recorded_at: datetime
    source_at: datetime | None
    mood: Mood


class Reaction(Contract):
    response_id: UUID
    turn_id: UUID
    generated_at: datetime
    delivery_status: str
    reaction_hint: str | None


class Delivery(Contract):
    response_id: UUID
    turn_id: UUID
    delivered_at: datetime
    source_current: Literal[True]


class UserEstimate(Contract):
    label: str
    confidence: float = Field(ge=0,le=1)
    expires_at: datetime
    source_turn_id: UUID
    appraisal_id: UUID
    review_version: int
    epistemic_status: Literal["TENTATIVE_UNCALIBRATED"]
    source_turn_at: datetime
    source_event_id: UUID
    event_id: UUID


class Appraisal(Contract):
    appraisal_id: UUID
    source_turn_id: UUID
    source_event_id: UUID
    event_id: UUID
    source_turn_at: datetime
    created_at: datetime
    state_version: str | None
    applied: bool
    mood_contributed: bool
    source_eligible: bool
    signal_kind: str | None
    # Historical labels are not fallback current estimates.
    estimate_recorded: bool | None


class AffectView(Contract):
    instance_id: UUID
    observed_at: datetime
    evidence_revision: str
    display_until: datetime
    version: str
    baseline: Mood
    persistent_mood: Mood | None
    mood_status: str
    last_source_at: datetime | None
    stored_sample: MoodSample | None
    immediate_reaction: Reaction | None
    last_delivery_evidence: Delivery | None
    expression_status: Literal["NOT_RECORDED"]
    tentative_user_affect: UserEstimate | None
    appraisals: list[Appraisal] = Field(max_length=32)
    appraisals_truncated: bool
    reactions: list[Reaction] = Field(max_length=32)
    reactions_truncated: bool


class Preference(Contract):
    preference_key: str
    scope_key: str
    preference_value: str
    status: str
    version: str
    source_turn_id: UUID
    updated_at: datetime
    event_id: UUID | None
    previous_version: str | None
    previous_value: str | None
    previous_event_id: UUID | None
    previous_source_turn_id: UUID | None


class Interaction(Contract):
    observation_id: UUID
    source_turn_id: UUID
    source_event_id: UUID
    event_id: UUID
    source_turn_at: datetime
    recorded_at: datetime
    feedback: str | None
    interaction_count: str | None
    previous_count: str | None
    previous_event_id: UUID | None


class RelationshipView(Contract):
    instance_id: UUID
    observed_at: datetime
    evidence_revision: str
    display_until: datetime
    version: str
    interaction_count: str
    familiarity: float
    rapport: float | None
    rapport_status: str
    last_interaction_at: datetime | None
    preferences: list[Preference] = Field(max_length=16)
    preferences_truncated: bool
    interactions: list[Interaction] = Field(max_length=32)
    interactions_truncated: bool


class ReflectionContent(Contract):
    subject: str
    content: str = Field(max_length=600)
    confidence: float = Field(ge=0,le=1)
    temporal_scope: str
    epistemic_status: Literal["MODEL_INTERPRETED"]


class PrivateReflection(Contract):
    reflection_id: UUID
    operation_id: UUID
    conversation_id: UUID
    evidence_turn_id: UUID
    kind: str
    review_status: str
    review_version: str
    processed_through_sequence: str
    created_at: datetime
    content: ReflectionContent | None


class PrivateReflectionPage(Contract):
    instance_id: UUID
    observed_at: datetime
    evidence_revision: str
    display_until: datetime
    records: list[PrivateReflection] = Field(max_length=16)
    next_before: Cursor | None
    truncated: bool


def _display_until(fence,now):
    deadline=now+timedelta(seconds=30)
    return min(deadline,fence.next_expiry) if fence.next_expiry is not None else deadline


def _private(connection,token,instance_id,content_class,project):
    def query(cur,identity):
        scope=(identity.user_id,identity.instance_id)
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute("SET LOCAL lock_timeout='2s'")
        try:
            fence=capture_historical_read_fence(cur,*scope)
            cur.execute("SELECT clock_timestamp() AS now")
            now=cur.fetchone()["now"]
            result,fence=project(cur,identity,fence,now)
            require_historical_read_fence(cur,*scope,fence)
            return result
        except (StaleConversation,VersionConflict):
            raise PermissionDenied("private evidence changed") from None
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_PRIVATE,
                            query,content_scope=content_class)


def read_affect(connection,token,instance_id):
    def project(cur,identity,fence,now):
        uid,iid=identity.user_id,identity.instance_id
        # Reuse actual F2b owner-qualified projection including candidate-
        # first correction/dismissal/expiry semantics and decay.
        p=_emotion(cur,identity,fence,now)
        cur.execute("""SELECT version,updated_at,last_source_at,evidence_revision,evidence_next_expiry,
                    valence,arousal,engagement FROM persona_emotion_state
                    WHERE user_id=%s AND instance_id=%s""",(uid,iid))
        state=cur.fetchone()
        sample=None
        if state is not None:
            if state["version"]!=p["version"]:
                raise PermissionDenied("emotion head changed")
            if projection_current(state,fence):
                fence=fence_with_expiry(fence,state["evidence_next_expiry"])
                sample=MoodSample(version=str(state["version"]),recorded_at=state["updated_at"],
                    source_at=state["last_source_at"],mood=Mood(**{k:state[k] for k in Mood.model_fields}))
        cue=p["tentative_user_affect"]
        estimate=None
        if cue:
            fence=fence_with_expiry(fence,cue["expires_at"])
            cur.execute("""SELECT source_turn_at,source_event_id,event_id FROM emotion_appraisals
                WHERE user_id=%s AND instance_id=%s AND appraisal_id=%s""",(uid,iid,cue["appraisal_id"]))
            evidence=cur.fetchone()
            if evidence is None:
                raise PermissionDenied("appraisal changed")
            estimate=UserEstimate(**cue,**evidence)
        cur.execute("""SELECT appraisal_id,conversation_id,source_turn_id,source_event_id,event_id,
            source_turn_at,created_at,state_version,applied,mood_contributed,signal_kind,
            user_affect_label IS NOT NULL AS estimate_recorded
            FROM emotion_appraisals WHERE user_id=%s AND instance_id=%s
            ORDER BY created_at DESC,appraisal_id DESC LIMIT 33""",(uid,iid))
        rows=cur.fetchall()
        eligible=current_sources(cur,uid,iid,rows[:PAGE])
        appraisals=[Appraisal(**{k:r[k] for k in ("appraisal_id","source_turn_id","source_event_id","event_id",
                    "source_turn_at","created_at","applied","mood_contributed")},
                    state_version=number(r["state_version"]),source_eligible=r["source_turn_id"] in eligible,
                    signal_kind=r["signal_kind"] if r["source_turn_id"] in eligible else None,
                    estimate_recorded=r["estimate_recorded"] if r["source_turn_id"] in eligible else None)
                    for r in rows[:PAGE]]
        # Same source and response-lineage checks as F2b. All recent
        # committed response rows, including missing hints, are samples.
        # Historical hints are never promoted to the current reaction.
        cur.execute("""WITH candidates AS MATERIALIZED (
            SELECT response_id,turn_id,conversation_id,user_id,instance_id,
                generated_at,delivery_status,reaction_hint
            FROM conversation_responses WHERE user_id=%s AND instance_id=%s
            ORDER BY generated_at DESC,response_id DESC LIMIT 33
        ) SELECT response_id,turn_id,generated_at,delivery_status,
            CASE WHEN raw_context_sources_current(user_id,instance_id,conversation_id,ARRAY[turn_id])
              AND response_lineage_current(response_id,user_id,instance_id)
              THEN reaction_hint END AS reaction_hint FROM candidates
            ORDER BY generated_at DESC,response_id DESC""",(uid,iid))
        reactions=cur.fetchall()
        # A retained response lineage can have its own earlier expiry.
        # Order publication before that exact boundary as well as the
        # shared Memory expiry and tentative cue deadline.
        response_ids={r["response_id"] for r in reactions[:PAGE] if r["reaction_hint"] is not None}
        for item in (p["immediate_reaction"],p["last_delivery_evidence"]):
            if item is not None:
                response_ids.add(item["response_id"])
        if response_ids:
            cur.execute("""SELECT min(next_expiry) AS next_expiry FROM conversation_response_lineage
                WHERE user_id=%s AND instance_id=%s AND response_id=ANY(%s::uuid[])""",
                (uid,iid,sorted(response_ids)))
            fence=fence_with_expiry(fence,cur.fetchone()["next_expiry"])
        return AffectView(instance_id=iid,observed_at=now,evidence_revision=str(fence.revision),display_until=_display_until(fence,now),
            version=str(p["version"]),baseline=p["baseline"],persistent_mood=p["persistent_mood"],
            mood_status=p["mood_status"],last_source_at=p["last_source_at"],stored_sample=sample,
            immediate_reaction=p["immediate_reaction"],last_delivery_evidence=p["last_delivery_evidence"],
            expression_status=p["expression_status"],tentative_user_affect=estimate,
            appraisals=appraisals,appraisals_truncated=len(rows)>PAGE,
            reactions=[Reaction(**r) for r in reactions[:PAGE]],reactions_truncated=len(reactions)>PAGE),fence
    return _private(connection,token,instance_id,InspectionContent.AFFECT,project)


def read_relationship(connection,token,instance_id):
    def project(cur,identity,fence,now):
        uid,iid=identity.user_id,identity.instance_id
        p=_relationship(cur,identity,fence,PRIVATE_PAGE,now)
        preferences=[]
        for pref in p["preferences"]:
            # Display an exact historical old/new pair only for the current
            # active slot, and only if both retained revisions are source-
            # eligible. The old value never becomes current guidance.
            # Do not expose historical free-text topic scope values.
            cur.execute("""SELECT newer.event_id,older.version AS previous_version,
                older.event_id AS previous_event_id,older.source_turn_id AS previous_source_turn_id,
                CASE WHEN ((newer.preference_key='RESPONSE_LENGTH' AND older.preference_value IN ('SHORT','NORMAL','DETAILED'))
                           OR (newer.preference_key='EMOJI_USE' AND older.preference_value IN ('ON','OFF'))
                           OR (newer.preference_key='PROACTIVE_MESSAGES' AND older.preference_value IN ('ALLOW','DISALLOW')))
                      AND older.status='ACTIVE' AND newer.status='ACTIVE'
                      AND dialogue_turn_current(older.user_id,older.instance_id,
                            older.source_conversation_id,older.source_turn_id)
                      AND dialogue_turn_current(newer.user_id,newer.instance_id,
                            newer.source_conversation_id,newer.source_turn_id)
                     THEN older.preference_value END AS previous_value
                FROM relationship_preference_revisions newer
                JOIN current_relationship_preferences latest ON latest.user_id=newer.user_id
                    AND latest.instance_id=newer.instance_id AND latest.preference_key=newer.preference_key
                    AND latest.scope_key=newer.scope_key AND latest.version=newer.version
                LEFT JOIN relationship_preference_revisions older ON older.user_id=newer.user_id
                    AND older.instance_id=newer.instance_id AND older.preference_key=newer.preference_key
                    AND older.scope_key=newer.scope_key AND older.version=newer.version-1
                WHERE newer.user_id=%s AND newer.instance_id=%s AND newer.preference_key=%s
                    AND newer.scope_key=%s AND newer.version=%s AND latest.status='ACTIVE'""",
                (uid,iid,pref["preference_key"],pref["scope_key"],pref["version"]))
            row=cur.fetchone()
            if row is None:
                # Legacy missing revision provenance remains unknown. The
                # existing historical fence still rejects a changed slot.
                row=dict(event_id=None,previous_version=None,previous_value=None,
                         previous_event_id=None,previous_source_turn_id=None)
            preferences.append(Preference(**{**pref,"version":str(pref["version"])},
                event_id=row["event_id"],previous_version=number(row["previous_version"]),
                previous_value=row["previous_value"],previous_event_id=row["previous_event_id"],
                previous_source_turn_id=row["previous_source_turn_id"]))
        # Exact adjacent retained interaction records: no reconstruction
        # of historical rapport, familiarity or superseded preference values.
        stream=uuid5(NAMESPACE_URL,f"persona-agent/relationship/{uid}/{iid}")
        cur.execute("""WITH candidates AS MATERIALIZED (
            SELECT o.observation_id,o.conversation_id,o.source_turn_id,o.source_event_id,o.event_id,
                o.source_turn_at,o.feedback,e.recorded_at,e.stream_sequence,
                e.payload->'interaction_count' AS interaction_count
            FROM relationship_observations o JOIN events e ON e.event_id=o.event_id
                AND e.user_id=o.user_id AND e.instance_id=o.instance_id
            WHERE o.user_id=%s AND o.instance_id=%s AND e.stream_id=%s
                AND e.event_type='relationship.interaction.recorded.v1'
            ORDER BY e.stream_sequence DESC LIMIT 33
        ) SELECT * FROM candidates ORDER BY stream_sequence DESC""",(uid,iid,stream))
        rows=cur.fetchall()
        eligible=current_sources(cur,uid,iid,rows)
        def count(r):
            v=r["interaction_count"]
            return v if r["source_turn_id"] in eligible and type(v) is int and 0<=v<=2**63-1 else None
        interactions=[]
        for i,r in enumerate(rows[:PAGE]):
            v=count(r)
            prior=rows[i+1] if i+1<len(rows) else None
            old=count(prior) if prior else None
            # Only retained adjacent count values establish old/new; a
            # missing/withdrawn predecessor remains a gap, never zero.
            if v is None or old is None or v!=old+1:
                old=None
            interactions.append(Interaction(**{k:r[k] for k in ("observation_id","source_turn_id",
                "source_event_id","event_id","source_turn_at","recorded_at")},
                feedback=r["feedback"] if r["source_turn_id"] in eligible else None,
                interaction_count=number(v),previous_count=number(old),
                previous_event_id=prior["event_id"] if old is not None else None))
        return RelationshipView(instance_id=iid,observed_at=now,evidence_revision=str(fence.revision),display_until=_display_until(fence,now),
            version=str(p["version"]),interaction_count=str(p["interaction_count"]),
            familiarity=p["familiarity"],rapport=p["rapport"],rapport_status=p["rapport_status"],
            last_interaction_at=p["last_interaction_at"],
            preferences=preferences,
            preferences_truncated=p["preferences_truncated"],interactions=interactions,
            interactions_truncated=len(rows)>PAGE),fence
    return _private(connection,token,instance_id,InspectionContent.RELATIONSHIP,project)


def read_private_reflections(connection,token,instance_id,request:ReflectionRequest):
    def project(cur,identity,fence,now):
        before=PageCursor(request.before.at,request.before.id) if request.before else None
        p=_fixed_page(cur,identity,_SPECS["thoughts"],PRIVATE_PAGE,before)
        return PrivateReflectionPage(instance_id=identity.instance_id,observed_at=now,
            evidence_revision=str(fence.revision),display_until=_display_until(fence,now),records=[PrivateReflection(**{**r,
                "review_version":str(r["review_version"]),
                "processed_through_sequence":str(r["processed_through_sequence"])}) for r in p["records"]],
            next_before=Cursor(at=p["next_before"].at,id=p["next_before"].id) if p["next_before"] else None,
            truncated=p["truncated"]),fence
    return _private(connection,token,instance_id,InspectionContent.COGNITION,project)


class AccessRequest(Contract):
    domain: View
    evidence_revision: str = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")
    display_until: AwareDatetime


class Access(Contract):
    instance_id: UUID
    observed_at: datetime
    valid: bool


def check_private_display(connection,token,instance_id,request:AccessRequest):
    # Reauthorize the exact content class without refetching content or
    # rebuilding the owner projection. No read can renew the display bound.
    def project(cur,identity,fence,now):
        valid=(str(fence.revision)==request.evidence_revision and
               now<request.display_until<=now+timedelta(seconds=30))
        return Access(instance_id=identity.instance_id,observed_at=now,valid=valid),fence
    return _private(connection,token,instance_id,InspectionContent(request.domain),project)
