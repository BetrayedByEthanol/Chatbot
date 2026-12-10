"""Consent-gated, bounded owner projections for the local inspector.

No inspection identity is converted to an execution actor. A private result
is released only by the F1 audited transaction, under the exact content
class, the existing owner source policy and a late historical read fence.
Never select arbitrary payloads, raw model prompts, secrets/configuration,
or superseded private values as a fallback. This is not a general transcript
privacy classifier: authorized eligible user text can itself contain secrets.
"""
from dataclasses import dataclass
from uuid import UUID

from .application_contracts import InspectionContent
from .conversation_contracts import StaleConversation
from .inspection import InspectionAction,_authorized_read
from .inspection_views import PageCursor
from .memory_read_policy import (
    capture_historical_read_fence,require_historical_read_fence,
    eligible_record_sql,eligible_episode_source_sql,summary_range_current_sql,
)
from .cognitive_lineage import reflection_lineage_current_sql
from .affect_lineage import fence_with_expiry
from .runtime import PermissionDenied,VersionConflict


MAX_PRIVATE_PAGE=50
MAX_AFFECT_REPLAY=128


@dataclass(frozen=True,slots=True)
class PrivateSpec:
    content_class: InspectionContent
    table: str
    alias: str
    id: str
    at: str
    metadata: tuple[str,...]
    fields: tuple[str,...]
    predicate: str


C=InspectionContent
# Predicates belong to existing domain owners. The limited candidate page
# precedes eligibility evaluation so a long ineligible history cannot force
# an unbounded scan merely to fill a page. Withheld rows expose only metadata.
_SPECS={
    "memory":PrivateSpec(C.MEMORY,"memory_records","m","memory_id","updated_at",
        ("memory_id","memory_kind","record_status","version","source_conversation_id",
         "source_turn_id","expires_at","updated_at"),
        ("subject_key","predicate_key","value_text","confidence","epistemic_status"),
        eligible_record_sql("m")),
    "episodes":PrivateSpec(C.MEMORY,"memory_episodes","memory_episodes","episode_id","created_at",
        ("episode_id","summary_id","conversation_id","source_turn_id","source_sequence","created_at"),
        ("topic","description","confidence","epistemic_status"),
        "memory_episodes.privacy_class='NORMAL' AND "+eligible_episode_source_sql()),
    "summaries":PrivateSpec(C.CONVERSATION,"conversation_summaries","s","summary_id","created_at",
        ("summary_id","conversation_id","start_sequence","end_sequence","first_turn_id","last_turn_id","created_at"),
        ("summary_text",),
        "s.source_turn_ids IS NOT NULL AND "+summary_range_current_sql("s")),
    "dialogue":PrivateSpec(C.CONVERSATION,"dialogue_threads","d","thread_id","updated_at",
        ("thread_id","conversation_id","attention_status","resolution_status","origin_turn_id","last_turn_id","revision","updated_at"),
        ("title","next_conversational_action"),
        "FALSE"),  # actual content is selected only from the owner's current view below
    "dialogue-acts":PrivateSpec(C.CONVERSATION,"dialogue_pending_acts","a","act_id","updated_at",
        ("act_id","conversation_id","thread_id","kind","status","source_response_id","resolution_turn_id","updated_at"),
        ("label",),"FALSE"),
    "thoughts":PrivateSpec(C.COGNITION,"cognitive_reflections","r","reflection_id","created_at",
        ("reflection_id","operation_id","conversation_id","evidence_turn_id","kind",
         "review_status","review_version","processed_through_sequence","created_at"),
        ("subject","content","confidence","temporal_scope","epistemic_status"),
        "r.review_status='PROPOSED' AND "+reflection_lineage_current_sql()),
    "tasks":PrivateSpec(C.WORKFLOW,"goal_tasks","t","task_id","updated_at",
        ("task_id","goal_id","status","version","executor","deadline","updated_at"),
        ("title","action_description","completion_criterion","evidence_requirement","evidence_policy"),
        "workflow_task_plan_current(t.user_id,t.instance_id,t.task_id)"),
    "strategies":PrivateSpec(C.WORKFLOW,"goal_strategies","s","strategy_id","created_at",
        ("strategy_id","goal_id","status","origin","created_event_id","created_at"),
        ("title","approach","suitability_note"),
        "workflow_source_current(s.user_id,s.instance_id,s.source_conversation_id,s.source_turn_id,NULL) "
        "AND strategy_research_usable(s.user_id,s.instance_id,s.strategy_id)"),
}
SPECIAL_PRIVATE_CLASSES={
    "turns":C.CONVERSATION,"intentions":C.COGNITION,"prediction":C.COGNITION,
    "emotions":C.AFFECT,"relationship":C.RELATIONSHIP,"goals":C.WORKFLOW,
    "run-steps":C.WORKFLOW,
}
PRIVATE_VIEWS=tuple(_SPECS)+tuple(SPECIAL_PRIVATE_CLASSES)
PRIVATE_PAGED=tuple(_SPECS)+("turns","intentions","goals")


def _scope(identity):
    return identity.user_id,identity.instance_id


def _cursor(before):
    return (before.at if before else None,before.at if before else None,
            before.id if before else None)


def _page(rows,limit,at,id_field):
    records=[dict(r) for r in rows[:limit]]
    cursor=PageCursor(records[-1][at],records[-1][id_field]) if len(rows)>limit else None
    return {"records":records,"next_before":cursor,"truncated":cursor is not None,
            "semantics":"eligible private projection; null content is withheld, not missing stored data"}


def _json_fields(alias,fields):
    # Only server-owned fixed field definitions are used.
    return "jsonb_build_object("+",".join(f"'{key}',{alias}.{key}" for key in fields)+")"


def _fixed_page(cur,identity,spec,limit,before):
    alias=spec.alias
    if spec.table in ("dialogue_threads","dialogue_pending_acts"):
        current_view=("current_dialogue_threads" if spec.table=="dialogue_threads" else
                      "current_dialogue_acts")
        # Use the actual owner's masked next-action view rather than raw
        # thread text. A stale origin is withheld, not replaced with old text.
        content=f"""(SELECT {_json_fields("v",spec.fields)} FROM {current_view} v
                      WHERE v.user_id={alias}.user_id AND v.instance_id={alias}.instance_id
                        AND v.{spec.id}={alias}.{spec.id})"""
    else:
        content=f"CASE WHEN {spec.predicate} THEN {_json_fields(alias,spec.fields)} END"
    # Select source-owned candidates with stable keyset order, then evaluate
    # their existing policy. A sentinel row is never exposed.
    cur.execute(
        f"""WITH candidates AS MATERIALIZED (
               SELECT * FROM {spec.table} WHERE user_id=%s AND instance_id=%s
               AND (%s::timestamptz IS NULL OR ({spec.at},{spec.id})<(%s,%s))
               ORDER BY {spec.at} DESC,{spec.id} DESC LIMIT %s)
            SELECT {",".join(f"{alias}.{field}" for field in spec.metadata)},
                   {content} AS content
            FROM candidates {alias}
            ORDER BY {alias}.{spec.at} DESC,{alias}.{spec.id} DESC""",
        (*_scope(identity),*_cursor(before),limit+1))
    return _page(cur.fetchall(),limit,spec.at,spec.id)


def _turn_page(cur,identity,limit,before):
    # Memory's raw-history gate is deliberately stricter than showing every
    # stored transcript. Only delivered response text is eligible; do not
    # expose pending generation or nonreusable/legacy raw lineage.
    cur.execute(
        """WITH candidates AS MATERIALIZED (
             SELECT * FROM conversation_turns WHERE user_id=%s AND instance_id=%s
             AND (%s::timestamptz IS NULL OR (created_at,turn_id)<(%s,%s))
             ORDER BY created_at DESC,turn_id DESC LIMIT %s
           ), checked AS MATERIALIZED (
             SELECT t.*,raw_context_sources_current(t.user_id,t.instance_id,t.conversation_id,
                         ARRAY[t.turn_id]) AS eligible FROM candidates t
           )
           SELECT t.turn_id,t.conversation_id,t.sequence,t.status,t.created_at,
                  r.response_id,r.delivery_status,r.generated_at,r.delivered_at,
                  CASE WHEN t.eligible THEN jsonb_build_object('input_text',t.input_text) END AS content,
                  CASE WHEN t.eligible AND r.delivery_status='DELIVERED'
                         AND NOT r.knowledge_excerpt
                         AND response_lineage_current(r.response_id,t.user_id,t.instance_id)
                         AND NOT EXISTS (SELECT 1 FROM conversation_response_raw_lineage raw
                            WHERE raw.response_id=r.response_id AND raw.user_id=t.user_id
                              AND raw.instance_id=t.instance_id AND NOT raw.reusable)
                       THEN r.response_text END AS delivered_response
           FROM checked t LEFT JOIN conversation_responses r ON r.turn_id=t.turn_id
             AND r.user_id=t.user_id AND r.instance_id=t.instance_id
           ORDER BY t.created_at DESC,t.turn_id DESC""",
        (*_scope(identity),*_cursor(before),limit+1))
    return _page(cur.fetchall(),limit,"created_at","turn_id")


def _intention_page(cur,identity,limit,before):
    cur.execute(
        f"""WITH candidates AS MATERIALIZED (
              SELECT * FROM cognitive_intentions WHERE user_id=%s AND instance_id=%s
              AND (%s::timestamptz IS NULL OR (created_at,intention_id)<(%s,%s))
              ORDER BY created_at DESC,intention_id DESC LIMIT %s)
            SELECT i.intention_id,i.reflection_id,i.status,i.already_asked,i.expires_at,i.created_at,
                   CASE WHEN i.status='PROPOSED' AND NOT i.already_asked
                         AND i.expires_at>clock_timestamp() AND r.kind='INTENTION'
                         AND r.review_status='PROPOSED' AND {reflection_lineage_current_sql()}
                     THEN jsonb_build_object('trigger',i.trigger_text,'intention',r.content,
                        'confidence',r.confidence,'evidence_turn_id',r.evidence_turn_id) END AS content
            FROM candidates i JOIN cognitive_reflections r ON r.reflection_id=i.reflection_id
              AND r.user_id=i.user_id AND r.instance_id=i.instance_id
            ORDER BY i.created_at DESC,i.intention_id DESC""",
        (*_scope(identity),*_cursor(before),limit+1))
    return _page(cur.fetchall(),limit,"created_at","intention_id")


def _goal_page(cur,identity,limit,before):
    from .goal_outcome import _goal_source_current
    from .goal_alignment import goal_alignment
    cur.execute(
        """SELECT * FROM goal_records WHERE user_id=%s AND instance_id=%s
           AND (%s::timestamptz IS NULL OR (updated_at,goal_id)<(%s,%s))
           ORDER BY updated_at DESC,goal_id DESC LIMIT %s""",
        (*_scope(identity),*_cursor(before),limit+1))
    records=[]
    for row in cur.fetchall():
        # Direct owner approval remains inspectable after closure. Delegated
        # content uses the stricter existing active-lineage proof; no attempt
        # to reconstruct authorization for an inactive delegated record.
        eligible=(_goal_source_current(cur,row) if row["creation_authority"]=="USER_APPROVED" else
                  goal_alignment(cur,*_scope(identity),row["goal_id"])[0]=="ELIGIBLE")
        records.append({**{k:row[k] for k in ("goal_id","parent_goal_id","depth","status","version",
                        "horizon","target_at","updated_at","creation_authority")},
            "content":{k:row[k] for k in ("title","desired_outcome","success_criterion")} if eligible else None})
    return _page(records,limit,"updated_at","goal_id")


def _emotion(cur,identity,fence,now):
    from .emotion_state import _BASELINE,_decay,effective_emotion_projection,current_user_affect
    cur.execute("SELECT * FROM persona_emotion_state WHERE user_id=%s AND instance_id=%s",_scope(identity))
    stored=cur.fetchone()
    state=effective_emotion_projection(cur,*_scope(identity),stored,fence,limit=MAX_AFFECT_REPLAY)
    keys=("valence","arousal","engagement")
    baseline={k:float(stored["baseline_"+k]) for k in keys} if stored else dict(zip(keys,_BASELINE))
    mood=None if stored is not None and state is None else {
        k:round(_decay(float(state[k]),baseline[k],state["last_source_at"],now),3)
            if state is not None and state["last_source_at"] else baseline[k] for k in keys}
    cue=current_user_affect(cur,*_scope(identity),now)
    # Rule appraisal evidence is not a recorded immediate reaction or proof
    # that the response actually expressed it. Do not reclassify old text.
    cur.execute(
        """SELECT appraisal_id,conversation_id,source_turn_id,signal_kind,source_turn_at,
                  applied,mood_contributed,state_version
           FROM emotion_appraisals WHERE user_id=%s AND instance_id=%s
           ORDER BY source_turn_at DESC,appraisal_id DESC LIMIT 1""",_scope(identity))
    appraisal=cur.fetchone()
    if appraisal:
        from .affect_lineage import source_current
        if not source_current(cur,*_scope(identity),appraisal["conversation_id"],appraisal["source_turn_id"]):
            appraisal=None
    # Candidate-first: only the latest committed response is examined.
    # A missing/invalidated hint must not resurrect an older reaction.
    cur.execute(
        """WITH latest AS MATERIALIZED (
               SELECT r.response_id,r.turn_id,r.conversation_id,r.user_id,r.instance_id,
                      r.reaction_hint,r.generated_at,r.delivery_status
               FROM conversation_responses r WHERE r.user_id=%s AND r.instance_id=%s
               ORDER BY generated_at DESC,response_id DESC LIMIT 1
           )
           SELECT response_id,turn_id,generated_at,delivery_status,
                  CASE WHEN raw_context_sources_current(user_id,instance_id,conversation_id,ARRAY[turn_id])
                         AND response_lineage_current(response_id,user_id,instance_id)
                       THEN reaction_hint END AS reaction_hint FROM latest""",_scope(identity))
    latest=cur.fetchone()
    reaction=(dict(latest) if latest and latest["reaction_hint"] is not None else None)
    # Delivery correlation is evidence of output, not proof of expressed
    # affect. Do not copy the response text into an AFFECT-only view.
    cur.execute(
        """WITH latest_delivery AS MATERIALIZED (
               SELECT r.response_id,r.turn_id,r.conversation_id,r.user_id,r.instance_id,
                      r.delivered_at,r.reaction_hint
               FROM conversation_responses r WHERE r.user_id=%s AND r.instance_id=%s
                 AND r.delivery_status='DELIVERED'
               ORDER BY delivered_at DESC,response_id DESC LIMIT 1
           )
           SELECT response_id,turn_id,delivered_at,
                  CASE WHEN raw_context_sources_current(user_id,instance_id,conversation_id,ARRAY[turn_id])
                         AND response_lineage_current(response_id,user_id,instance_id)
                       THEN true ELSE false END AS source_current
           FROM latest_delivery""",_scope(identity))
    delivered=cur.fetchone()
    return {"as_of":now,"version":stored["version"] if stored else 0,
            "baseline":baseline,"persistent_mood":mood,
            "mood_status":"REPLAY_BOUND_EXCEEDED" if mood is None else "OWNER_PROJECTED",
            "last_source_at":stored["last_source_at"] if stored else None,
            "last_recorded_appraisal":dict(appraisal) if appraisal else None,
            "immediate_reaction":reaction,"last_expressed_affect":None,
            "reaction_semantics":"recorded intended guidance in committed response context; not observed expression",
            "expression_status":"NOT_RECORDED",
            "last_delivery_evidence":dict(delivered) if delivered and delivered["source_current"] else None,
            "expression_semantics":"eligible acknowledged delivery; no validated affect label or playback measurement",
            "tentative_user_affect":({"label":cue["user_affect_label"],"confidence":float(cue["confidence"]),
                "expires_at":cue["expires_at"],"source_turn_id":cue["source_turn_id"],
                "appraisal_id":cue["appraisal_id"],"review_version":1,
                "epistemic_status":"TENTATIVE_UNCALIBRATED"} if cue else None),
            "semantics":"simulated persona mood; user affect is a tentative owner estimate, not verified emotion"}


def _relationship(cur,identity,fence,limit,now):
    from .relationship_state import effective_rapport
    cur.execute("SELECT * FROM relationship_state WHERE user_id=%s AND instance_id=%s",_scope(identity))
    state=cur.fetchone()
    rapport=effective_rapport(cur,*_scope(identity),state,fence,limit=MAX_AFFECT_REPLAY)
    cur.execute(
        """SELECT preference_key,scope_key,preference_value,status,version,source_turn_id,updated_at
           FROM current_relationship_preferences WHERE user_id=%s AND instance_id=%s AND status='ACTIVE'
           ORDER BY preference_key,scope_key LIMIT %s""",(*_scope(identity),limit+1))
    rows=cur.fetchall()
    return {"as_of":now,"version":state["version"] if state else 0,
            "interaction_count":state["interaction_count"] if state else 0,
            "familiarity":float(state["familiarity"]) if state else 0.0,"rapport":rapport,
            "rapport_status":"REPLAY_BOUND_EXCEEDED" if rapport is None else "OWNER_PROJECTED",
            "last_interaction_at":state["last_interaction_at"] if state else None,
            "preferences":[dict(r) for r in rows[:limit]],"preferences_truncated":len(rows)>limit,
            "semantics":"recorded interactions and explicit preferences, not inferred attachment"}


def _run_steps(cur,identity,run_id,*,include_content=True):
    from .procedure_run_state import _verified_step_current
    from .procedure_runtime_branch import branch_state
    cur.execute(
        """SELECT *,workflow_run_current(user_id,instance_id,run_id) AS evidence_current
           FROM procedure_runs WHERE user_id=%s AND instance_id=%s AND run_id=%s""",
        (*_scope(identity),run_id))
    run=cur.fetchone()
    if run is None:
        raise PermissionDenied("inspection target unavailable")
    branch=branch_state(cur,run)
    cur.execute(
        """SELECT s.*,(s.status IN ('NOT_STARTED','NEEDS_REVIEW','AWAITING_DECISION','SKIPPED')
                     OR workflow_step_event_current(s.user_id,s.instance_id,s.last_step_event_id)) AS evidence_current
           FROM procedure_run_steps s WHERE user_id=%s AND instance_id=%s AND run_id=%s
           ORDER BY position LIMIT 21""",(*_scope(identity),run_id))
    rows=cur.fetchall()
    steps=[]
    for row in rows[:20]:
        if row["step_id"]==run["runtime_optional_step_id"] and branch=="REASSESSMENT_REQUIRED":
            row["evidence_current"]=False
        verified=_verified_step_current(cur,run,row)
        steps.append({**{k:row[k] for k in ("position","executor","status","version","last_step_event_id","evidence_current")},
            "independently_verified":verified,
            "content":{k:row[k] for k in ("step_id","instruction","success_test")} if include_content and run["evidence_current"] else None})
    return {"run":{k:run[k] for k in ("run_id","version","status","template_id","template_version",
                                    "variant_id","variant_revision","evidence_current")},
            "branch_state":branch,"steps":steps,"truncated":len(rows)>20,
            "semantics":"current run definition and qualified historical progress, not execution authority"}


def inspect_private_state(connection,token,instance_id,view,*,limit=20,before=None,
                          target_id=None,export=False):
    """Fixed private read or explicit export of the same eligible projection.

    Output format is not authorization. Export needs its independent F1
    permission; neither action enables capture, replay, or any owner write.
    """
    if (type(view) is not str or view not in PRIVATE_VIEWS
        or type(limit) is not int or not 1<=limit<=MAX_PRIVATE_PAGE
        or type(export) is not bool
        or (before is not None and (type(before) is not PageCursor or view not in PRIVATE_PAGED))
        or (view in ("prediction","run-steps") and type(target_id) is not UUID)
        or (view not in ("prediction","run-steps") and target_id is not None)):
        raise ValueError("invalid private inspection request")
    content_class=_SPECS[view].content_class if view in _SPECS else SPECIAL_PRIVATE_CLASSES[view]
    action=InspectionAction.EXPORT_PRIVATE if export else InspectionAction.READ_PRIVATE

    def query(cur,identity):
        # Limit the private query even for direct callers outside the CLI.
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute("SET LOCAL lock_timeout='2s'")
        try:
            fence=capture_historical_read_fence(cur,*_scope(identity))
            cur.execute("SELECT clock_timestamp() AS now")
            now=cur.fetchone()["now"]
            if view in _SPECS:
                result=_fixed_page(cur,identity,_SPECS[view],limit,before)
            elif view=="turns":
                result=_turn_page(cur,identity,limit,before)
            elif view=="intentions":
                result=_intention_page(cur,identity,limit,before)
                for row in result["records"]:
                    if row["content"] is not None:
                        fence=fence_with_expiry(fence,row["expires_at"])
            elif view=="goals":
                result=_goal_page(cur,identity,limit,before)
            elif view=="emotions":
                result=_emotion(cur,identity,fence,now)
                if result["tentative_user_affect"] is not None:
                    fence=fence_with_expiry(fence,result["tentative_user_affect"]["expires_at"])
            elif view=="relationship":
                result=_relationship(cur,identity,fence,limit,now)
            elif view=="run-steps":
                result=_run_steps(cur,identity,target_id)
            else:
                from .prediction_lifecycle import _read_prediction
                prediction=_read_prediction(cur,*_scope(identity),target_id)
                result={"prediction":prediction.model_dump(mode="json") if prediction is not None else None,
                        "semantics":"owner-qualified prediction; withheld or absent is not a forecast"}
            # Same transaction and late Memory fence as the owner. No owner
            # locks acquired after this fence, and no model/tool/network I/O.
            require_historical_read_fence(cur,*_scope(identity),fence)
        except (StaleConversation,VersionConflict):
            raise PermissionDenied("private evidence changed; retry inspection") from None
        return {**result,"content_scope":content_class.value,
                "access":"EXPORT_PRIVATE" if export else "READ_PRIVATE",
                "evidence_revision":fence.revision,"observed_at":now}

    return _authorized_read(connection,token,instance_id,action,query,content_scope=content_class)
