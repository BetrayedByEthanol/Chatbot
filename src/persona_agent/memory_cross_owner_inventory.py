"""Bounded identity-level dependency inventory with selected transitive edges.

One SQL statement provides a consistent snapshot of fixed known links.
Only UUIDs, versions, timestamps, enumerated states and explicit metadata
are projected; no content, semantic keys, raw payloads or content hashes.
"""
from .memory_cross_owner_contracts import DependencyIdentity,OWNERS,OWNER_SURFACES,SURFACE_OWNER,LIMIT,WORKFLOW_EXCLUSION_SURFACES
from .memory_restore_contracts import metadata_digest
from .runtime import VersionConflict

# These expressions are internal constants, never constructed from commands.
_SCOPE="a.user_id=%(uid)s AND a.instance_id=%(iid)s"
_TURN="a.source_turn_id IN (SELECT id FROM roots)"
_APPROVAL=_TURN+" OR a.approval_turn_id IN (SELECT id FROM roots)"
_SLOT="""EXISTS(SELECT 1 FROM target_slot t WHERE
    (a.memory_kind,a.subject_key,a.predicate_key)=(t.memory_kind,t.subject_key,t.predicate_key))"""
_RANGE="""EXISTS(SELECT 1 FROM conversation_turns t JOIN roots r ON r.id=t.turn_id
    WHERE t.user_id=a.user_id AND t.instance_id=a.instance_id AND t.conversation_id=a.conversation_id
      AND t.sequence BETWEEN a.start_sequence AND a.end_sequence)"""
_REF="""a.evidence_refs @> jsonb_build_array(jsonb_build_object('kind','MEMORY','id',%(mid)s::text))"""
_TURNS="ARRAY(SELECT id FROM roots)"
_CTES=f"""
WITH RECURSIVE roots AS MATERIALIZED (
    SELECT source_turn_id AS id FROM memory_source_withdrawals
    WHERE user_id=%(uid)s AND instance_id=%(iid)s AND memory_id=%(mid)s
), target_slot AS MATERIALIZED (
    SELECT memory_kind,subject_key,predicate_key FROM memory_records
    WHERE user_id=%(uid)s AND instance_id=%(iid)s AND memory_id=%(mid)s
), responses AS MATERIALIZED (
    SELECT a.response_id AS id FROM conversation_responses a WHERE {_SCOPE} AND
       conversation_evidence_withdrawn_dependency(a.user_id,a.instance_id,a.response_id,%(mid)s,'response')
), summaries AS MATERIALIZED (
    SELECT a.summary_id AS id FROM conversation_summaries a WHERE {_SCOPE} AND
       conversation_summary_withdrawn_dependency(a.user_id,a.instance_id,a.summary_id,%(mid)s)
), episodes AS MATERIALIZED (
    SELECT a.episode_id AS id FROM memory_episodes a WHERE {_SCOPE} AND
       ({_TURN} OR a.summary_id IN (SELECT id FROM summaries))
), patterns AS MATERIALIZED (
    SELECT DISTINCT a.pattern_id AS id FROM memory_episode_pattern_evidence a
    WHERE {_SCOPE} AND a.episode_id IN (SELECT id FROM episodes)
), threads AS MATERIALIZED (
    SELECT a.thread_id AS id FROM dialogue_threads a WHERE {_SCOPE} AND
       dialogue_tool_withdrawn_dependency(a.user_id,a.instance_id,a.thread_id,%(mid)s,'thread')
), jobs AS MATERIALIZED (
    SELECT a.operation_id AS id FROM cognitive_jobs a WHERE {_SCOPE} AND
       (a.source_turn_ids && {_TURNS} OR a.source_episode_ids && ARRAY(SELECT id FROM episodes)
        OR (a.source_turn_ids IS NULL AND {_RANGE}))
), reflection_roots AS MATERIALIZED (
    SELECT a.reflection_id AS id FROM cognitive_reflections a WHERE {_SCOPE} AND
       (a.evidence_turn_id IN (SELECT id FROM roots) OR a.operation_id IN (SELECT id FROM jobs))
), reflections AS MATERIALIZED (
    SELECT id FROM reflection_roots
    UNION
    SELECT a.reflection_id AS id FROM cognitive_reflections a JOIN reflections p
        ON a.related_reflection_id=p.id WHERE {_SCOPE}
), goal_roots AS MATERIALIZED (
    SELECT a.goal_id AS id FROM goal_records a WHERE {_SCOPE} AND {_TURN}
    UNION SELECT a.goal_id FROM goal_evidence a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.evidence_id,%(mid)s,'goal_evidence')
    UNION SELECT a.goal_id FROM goal_outcome_assessments a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.assessment_id,%(mid)s,'goal_assessment')
    UNION SELECT a.goal_id FROM goal_strategies a WHERE {_SCOPE} AND {_TURN}
    UNION SELECT a.goal_id FROM goal_strategy_selections a WHERE {_SCOPE} AND {_TURN}
    UNION SELECT a.goal_id FROM goal_status_revisions a WHERE {_SCOPE} AND {_TURN}
    UNION SELECT a.goal_id FROM goal_tasks a WHERE {_SCOPE} AND ({_APPROVAL})
    UNION SELECT a.goal_id FROM task_outcome_reports a WHERE {_SCOPE} AND ({_APPROVAL})
    UNION SELECT a.goal_id FROM task_user_confirmations a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.confirmation_id,%(mid)s,'task_confirmation')
    UNION SELECT a.goal_id FROM task_priority_rules a WHERE {_SCOPE} AND ({_APPROVAL})
    UNION SELECT a.goal_id FROM external_strategy_research a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.research_id,%(mid)s,'research_authorization')
    UNION SELECT a.goal_id FROM research_synthesis_jobs a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.synthesis_id,%(mid)s,'synthesis_authorization')
    UNION SELECT a.goal_id FROM task_agent_completions a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.completion_id,%(mid)s,'task_agent_completion')
    UNION SELECT a.goal_id FROM task_research_completions a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.completion_id,%(mid)s,'task_research_completion')
    UNION SELECT a.goal_id FROM goal_strategy_effectiveness_reviews a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'strategy_effectiveness')
    UNION SELECT a.goal_id FROM goal_learning_reviews a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.learning_id,%(mid)s,'goal_learning')
    UNION SELECT a.parent_goal_id FROM goal_contribution_reviews a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'goal_contribution')
    UNION SELECT a.goal_id FROM goal_plan_reviews a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'goal_plan')
    UNION SELECT a.goal_id FROM goal_research_suitability_reviews a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'research_suitability')
    UNION SELECT a.goal_id FROM procedure_contribution_reviews a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'procedure_contribution')
), goals AS MATERIALIZED (
    SELECT id FROM goal_roots
    UNION
    SELECT a.goal_id AS id FROM goal_records a JOIN goals p ON a.parent_goal_id=p.id
        WHERE {_SCOPE}
), task_roots AS MATERIALIZED (
    SELECT a.task_id AS id FROM goal_tasks a WHERE {_SCOPE} AND
       (a.goal_id IN (SELECT id FROM goals) OR ({_APPROVAL}))
), tasks AS MATERIALIZED (
    SELECT id FROM task_roots
    UNION
    SELECT a.task_id AS id FROM task_dependencies a JOIN tasks p ON a.prerequisite_task_id=p.id
        WHERE {_SCOPE}
), variants AS MATERIALIZED (
    SELECT a.variant_id AS id FROM personalized_procedures a WHERE {_SCOPE} AND
        (a.goal_id IN (SELECT id FROM goals) OR EXISTS(SELECT 1 FROM personalized_procedure_revisions v
            WHERE v.user_id=a.user_id AND v.instance_id=a.instance_id AND v.variant_id=a.variant_id
            AND (v.source_turn_id IN (SELECT id FROM roots) OR v.approval_turn_id IN (SELECT id FROM roots))))
), runs AS MATERIALIZED (
    SELECT a.run_id AS id FROM procedure_runs a WHERE {_SCOPE} AND
       (({_APPROVAL}) OR a.task_id IN (SELECT id FROM tasks) OR a.variant_id IN (SELECT id FROM variants)
        OR workflow_retention_dependency(a.user_id,a.instance_id,a.run_id,%(mid)s,'run_source')
        OR EXISTS(SELECT 1 FROM procedure_runtime_branch_decisions d WHERE d.user_id=a.user_id AND d.instance_id=a.instance_id
            AND d.run_id=a.run_id AND workflow_retention_dependency(d.user_id,d.instance_id,d.decision_id,%(mid)s,'runtime_branch'))
        OR EXISTS(SELECT 1 FROM procedure_run_step_events s WHERE s.user_id=a.user_id
            AND s.instance_id=a.instance_id AND s.run_id=a.run_id AND
            (s.source_turn_id IN (SELECT id FROM roots) OR s.approval_turn_id IN (SELECT id FROM roots)
             OR s.response_id IN (SELECT id FROM responses)))
        OR EXISTS(SELECT 1 FROM procedure_run_evaluations e WHERE e.user_id=a.user_id AND e.instance_id=a.instance_id
            AND e.run_id=a.run_id AND workflow_retention_dependency(e.user_id,e.instance_id,e.evaluation_id,%(mid)s,'procedure_evaluation'))
        OR EXISTS(SELECT 1 FROM procedure_adaptation_proposals p WHERE p.user_id=a.user_id AND p.instance_id=a.instance_id
            AND p.run_id=a.run_id AND workflow_retention_dependency(p.user_id,p.instance_id,p.proposal_id,%(mid)s,'procedure_proposal'))
        OR EXISTS(SELECT 1 FROM procedure_agent_operation_authorizations g WHERE g.user_id=a.user_id AND g.instance_id=a.instance_id
            AND g.run_id=a.run_id AND workflow_retention_dependency(g.user_id,g.instance_id,g.operation_id,%(mid)s,'agent_authorization'))
        OR EXISTS(SELECT 1 FROM procedure_adaptation_proposals p JOIN procedure_adaptation_decisions d
              ON d.proposal_id=p.proposal_id AND d.user_id=p.user_id AND d.instance_id=p.instance_id
            WHERE p.user_id=a.user_id AND p.instance_id=a.instance_id AND p.run_id=a.run_id
              AND workflow_retention_dependency(d.user_id,d.instance_id,d.proposal_id,%(mid)s,'adaptation_decision')))
), operation_roots AS MATERIALIZED (
    SELECT id FROM jobs UNION
    SELECT a.operation_id FROM conversation_summary_jobs a WHERE {_SCOPE} AND {_RANGE}
    UNION SELECT a.operation_id FROM conversation_tool_calls a WHERE {_SCOPE}
        AND a.turn_id IN (SELECT id FROM roots) AND a.operation_id IS NOT NULL
    UNION SELECT a.operation_id FROM procedure_agent_operation_authorizations a WHERE {_SCOPE}
        AND (({_APPROVAL}) OR a.run_id IN (SELECT id FROM runs) OR a.task_id IN (SELECT id FROM tasks)
          OR workflow_retention_dependency(a.user_id,a.instance_id,a.operation_id,%(mid)s,'agent_authorization'))
    UNION SELECT a.research_id FROM external_strategy_research a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.research_id,%(mid)s,'research_authorization')
    UNION SELECT a.synthesis_id FROM research_synthesis_jobs a WHERE {_SCOPE}
        AND workflow_retention_dependency(a.user_id,a.instance_id,a.synthesis_id,%(mid)s,'synthesis_authorization')
    UNION SELECT a.operation_id FROM operations a WHERE {_SCOPE} AND a.task_id IN (SELECT id FROM tasks)
), journal AS MATERIALIZED (
    SELECT a.event_id AS id FROM events a WHERE {_SCOPE} AND
       (a.payload->>'memory_id'=%(mid)s::text
        OR a.payload->>'turn_id' IN (SELECT id::text FROM roots)
        OR a.payload->>'source_turn_id' IN (SELECT id::text FROM roots)
        OR a.payload->>'evidence_turn_id' IN (SELECT id::text FROM roots)
        OR a.payload->>'prior_source_turn_id' IN (SELECT id::text FROM roots)
        OR a.payload->>'response_id' IN (SELECT id::text FROM responses)
        OR a.payload->>'operation_id' IN (SELECT id::text FROM operation_roots)
        OR a.event_id IN (SELECT event_id FROM memory_disposition_bundle_events(%(uid)s,%(iid)s,%(mid)s)))
)
"""
# Relation, opaque identity and fixed evidence projection. Source/parent
# linkage means a review obligation, not proof the row contains the claim.
def _surface(name,table,key,where,fields=(),*,scope=_SCOPE,revision=None,related=None,basis="KNOWN_LINK_REVIEW"):
    meta="jsonb_build_object("+",".join(f"'{c}',a.{c}" for c in fields)+")" if fields else "'{}'::jsonb"
    if name in ("response","summary","episode","thread","referent","pending_act","tool_call","followup"):
        meta+=f"||jsonb_build_object('retention_excluded',conversation_retention_excluded(a.user_id,a.instance_id,a.{key},'{name}'))"
    if name in WORKFLOW_EXCLUSION_SURFACES.get(SURFACE_OWNER[name],()):
        uid,iid=("source_user_id","source_instance_id") if name=="template_publication" else ("user_id","instance_id")
        meta+=f"||jsonb_build_object('retention_excluded',workflow_retention_excluded(a.{uid},a.{iid},a.{key},'{name}'))"
    rev=f"a.{revision}::bigint" if revision else "NULL::bigint"
    rel=f"a.{related}" if related else "NULL::uuid"
    return f"""SELECT '{name}' AS surface,a.{key} AS object_id,{rev} AS revision,{rel} AS related_id,
        '{basis}' AS basis,{meta} AS metadata FROM {table} a WHERE ({scope}) AND ({where})"""


def _in(key,cte):
    return f"a.{key} IN (SELECT id FROM {cte})"


def _linked(key,cte,extra=_TURN):
    return _in(key,cte)+" OR ("+extra+")"


_SURFACES=(
    _surface("source_turn","conversation_turns","turn_id",_in("turn_id","roots"),
        ("conversation_id","sequence","status","updated_at","source_input_event_id"),basis="EXACT_WITHDRAWN_SOURCE"),
    _surface("response","conversation_responses","response_id",_in("response_id","responses"),
        ("turn_id","context_revision","delivery_status","generated_at","delivered_at")),
    _surface("raw_lineage","conversation_response_raw_lineage","response_id",_in("response_id","responses"),
        ("source_turn_ids","reusable","legacy_unbound")),
    _surface("summary","conversation_summaries","summary_id",_in("summary_id","summaries"),
        ("conversation_id","start_sequence","end_sequence","source_turn_ids","created_at"),basis="SOURCE_ARRAY_OR_LEGACY_RANGE"),
    _surface("summary_job","conversation_summary_jobs","operation_id",_RANGE,
        ("conversation_id","start_sequence","end_sequence","admission_attempt","summary_id"),basis="RANGE_REVIEW"),
    _surface("followup","conversation_assistant_followups","tool_call_id",
        _in("turn_id","roots")+" OR "+_in("delivery_turn_id","roots"),("turn_id","delivery_turn_id","delivered_at")),
    _surface("tool_call","conversation_tool_calls","tool_call_id",_in("turn_id","roots"),
        ("turn_id","operation_id","admission_state","followup_state","updated_at")),
    _surface("thread","dialogue_threads","thread_id",_in("thread_id","threads"),
        ("revision","origin_turn_id","last_turn_id","next_action_turn_id","next_action_response_id","attention_status","resolution_status","updated_at")),
    _surface("referent","dialogue_referents","referent_id",_linked("thread_id","threads"),("thread_id","source_turn_id","created_at")),
    _surface("pending_act","dialogue_pending_acts","act_id",_in("thread_id","threads")+" OR "+
        _in("source_response_id","responses")+" OR "+_in("resolution_turn_id","roots"),
        ("thread_id","source_response_id","resolution_turn_id","status","updated_at")),
    _surface("delivery_offer","application_delivery_offers","response_id",_in("response_id","responses"),
        ("selection_generation","offered_at"),related="session_id"),
    _surface("shared_memory","memory_records","memory_id",f"""a.memory_id<>%(mid)s AND ({_TURN}
        OR EXISTS(SELECT 1 FROM memory_revisions v WHERE v.user_id=a.user_id AND v.instance_id=a.instance_id
            AND v.memory_id=a.memory_id AND v.source_turn_id IN (SELECT id FROM roots))
        OR EXISTS(SELECT 1 FROM memory_claim_support s WHERE s.user_id=a.user_id AND s.instance_id=a.instance_id
            AND s.memory_id=a.memory_id AND s.source_turn_id IN (SELECT id FROM roots)))""",
        ("version","record_status","content_state","source_turn_id","updated_at"),basis="SHARED_EVIDENCE_NOT_ATTRIBUTED_COPY"),
    _surface("same_slot_explicit_candidate","memory_extraction_candidates","candidate_id",
        f"a.target_memory_id IS DISTINCT FROM %(mid)s AND ({_SLOT} OR {_TURN})",
        ("target_memory_id","target_version","source_turn_id","status"),basis="SAME_SLOT_OR_SHARED_SOURCE_NOT_ATTRIBUTED_COPY"),
    _surface("same_slot_model_candidate","memory_model_candidates","candidate_id",
        f"a.approved_memory_id IS DISTINCT FROM %(mid)s AND ({_SLOT} OR {_TURN})",
        ("approved_memory_id","approved_version","source_turn_id","status"),basis="SAME_SLOT_OR_SHARED_SOURCE_NOT_ATTRIBUTED_COPY"),
    _surface("explicit_report","explicit_memory_reports","source_turn_id",f"{_SLOT} OR {_TURN}",
        ("source_event_id",),basis="SAME_SLOT_OR_SHARED_SOURCE_NOT_ATTRIBUTED_COPY"),
    _surface("meaning_notice","memory_meaning_change_notices","source_turn_id",
        f"""{_TURN} OR EXISTS(SELECT 1 FROM target_slot t WHERE t.memory_kind='PERSONAL_MEANING'
            AND t.subject_key='user' AND t.predicate_key=a.predicate_key)""",("source_event_id",),
        basis="SAME_SLOT_OR_SHARED_SOURCE_NOT_ATTRIBUTED_COPY"),
    _surface("episode","memory_episodes","episode_id",_in("episode_id","episodes"),
        ("summary_id","source_turn_id","source_sequence","created_at")),
    _surface("pattern","memory_episode_patterns","pattern_id",_in("pattern_id","patterns"),("operation_id","version","created_at")),
    _surface("pattern_evidence","memory_episode_pattern_evidence","pattern_id",_in("pattern_id","patterns"),
        (),related="episode_id",basis="RELATED_OWNER_STATE"),
    _surface("entity_link","memory_entity_evidence_links","link_id",
        f"a.memory_id=%(mid)s OR {_TURN} OR "+_in("episode_id","episodes"),
        ("entity_id","memory_id","memory_version","episode_id","source_turn_id","event_id")),
    _surface("entity_revision","memory_entity_revisions","source_turn_id",_TURN,("entity_id","version","event_id")),
    _surface("entity_relationship_revision","memory_entity_relationship_revisions","source_turn_id",_TURN,
        ("relationship_id","version","event_id")),
    _surface("experience_marker","memory_experience_markers","source_turn_id",_TURN,("source_event_id","marked_at","attention_until")),
    _surface("recall_observation","memory_recall_observations","response_id",_REF+" OR "+_in("response_id","responses"),
        ("turn_id","observed_at")),
    _surface("retrieval_feedback","memory_retrieval_feedback","feedback_id",_in("response_id","responses")+" OR "+_in("feedback_turn_id","roots"),
        ("response_id","feedback_turn_id","event_id","recorded_at")),
    _surface("cognitive_job","cognitive_jobs","operation_id",_in("operation_id","jobs"),
        ("source_turn_ids","source_episode_ids","start_sequence","end_sequence","admission_attempt","committed_at")),
    _surface("reflection","cognitive_reflections","reflection_id",_in("reflection_id","reflections"),
        ("operation_id","evidence_turn_id","related_reflection_id","review_status","review_version")),
    _surface("intention","cognitive_intentions","intention_id",_in("reflection_id","reflections")+
        f""" OR EXISTS(SELECT 1 FROM cognitive_expectation_comparisons c WHERE c.user_id=a.user_id
            AND c.instance_id=a.instance_id AND c.comparison_id=a.comparison_id
            AND (c.source_turn_ids && {_TURNS} OR c.outcome_turn_id IN (SELECT id FROM roots)
                OR c.operation_id IN (SELECT id FROM jobs)))""",
        ("reflection_id","status","expires_at","comparison_id","expectation_revision_id","already_asked")),
    _surface("prediction","cognitive_predictions","prediction_id",
        f"a.source_turn_ids && {_TURNS} OR "+_in("commitment_turn_id","roots")+" OR "+_in("operation_id","jobs"),
        ("operation_id","expectation_revision_id","control_version","source_turn_ids","expires_at")),
    _surface("prediction_resolution","cognitive_prediction_resolutions","prediction_id",
        f"""a.outcome_turn_ids && {_TURNS} OR EXISTS(SELECT 1 FROM cognitive_predictions p
            WHERE p.user_id=a.user_id AND p.instance_id=a.instance_id AND p.prediction_id=a.prediction_id
              AND (p.source_turn_ids && {_TURNS} OR p.commitment_turn_id IN (SELECT id FROM roots)
                OR p.operation_id IN (SELECT id FROM jobs)))""",("operation_id","control_version","outcome_turn_ids","resolved_at")),
    _surface("expectation_comparison","cognitive_expectation_comparisons","comparison_id",
        f"a.source_turn_ids && {_TURNS} OR "+_in("outcome_turn_id","roots")+" OR "+_in("operation_id","jobs"),
        ("operation_id","expectation_revision_id","control_version","outcome_turn_id","source_turn_ids")),
    _surface("appraisal","emotion_appraisals","appraisal_id",_TURN,("source_turn_id","state_version","event_id","expires_at")),
    _surface("emotion_state","persona_emotion_state","instance_id","true",("version","evidence_revision","updated_at"),
        basis="SCOPE_AGGREGATE_NOT_ATTRIBUTED_COPY"),
    _surface("relationship_observation","relationship_observations","observation_id",_TURN,("source_turn_id","event_id","created_at")),
    _surface("relationship_preference_revision","relationship_preference_revisions","event_id",_TURN,("source_turn_id","version","status","updated_at")),
    _surface("relationship_state","relationship_state","instance_id","true",("version","evidence_revision","updated_at"),
        basis="SCOPE_AGGREGATE_NOT_ATTRIBUTED_COPY"),
    _surface("goal","goal_records","goal_id",_in("goal_id","goals"),("parent_goal_id","version","status","source_turn_id","updated_at")),
    _surface("goal_evidence","goal_evidence","evidence_id",_linked("goal_id","goals"),("goal_id","goal_version","source_turn_id","classification_status","event_id")),
    _surface("goal_assessment","goal_outcome_assessments","assessment_id",
        _in("goal_id","goals")+" OR workflow_retention_dependency(a.user_id,a.instance_id,a.assessment_id,%(mid)s,'goal_assessment')",
        ("goal_id","goal_version","source_turn_id","approval_turn_id","disposition","basis","event_id")),
    _surface("research_authorization","external_strategy_research","research_id",
        _in("goal_id","goals")+" OR workflow_retention_dependency(a.user_id,a.instance_id,a.research_id,%(mid)s,'research_authorization')",
        ("goal_id","goal_version","selection_generation","source_turn_id","approval_turn_id","event_id")),
    _surface("synthesis_authorization","research_synthesis_jobs","synthesis_id",
        _in("goal_id","goals")+" OR workflow_retention_dependency(a.user_id,a.instance_id,a.synthesis_id,%(mid)s,'synthesis_authorization')",
        ("goal_id","goal_version","research_id","reference_generation","source_turn_id","approval_turn_id","event_id")),
    _surface("strategy","goal_strategies","strategy_id",_linked("goal_id","goals"),("goal_id","source_turn_id","status","created_event_id")),
    _surface("strategy_selection","goal_strategy_selections","selection_id",_linked("goal_id","goals"),
        ("goal_id","strategy_id","goal_version","source_turn_id","event_id")),
    _surface("goal_status_revision","goal_status_revisions","revision_id",_linked("goal_id","goals"),("goal_id","goal_version","source_turn_id","new_status","event_id")),
    _surface("task","goal_tasks","task_id",_in("task_id","tasks"),("goal_id","version","status","source_turn_id","approval_turn_id","updated_at")),
    _surface("task_dependency","task_dependencies","task_id",_in("task_id","tasks")+" OR "+_in("prerequisite_task_id","tasks"),
        ("goal_id","event_id"),related="prerequisite_task_id",basis="RELATED_OWNER_STATE"),
    _surface("task_outcome","task_outcome_reports","report_id",_linked("task_id","tasks",_APPROVAL),
        ("task_id","source_turn_id","approval_turn_id","classification_status","event_id")),
    _surface("task_confirmation","task_user_confirmations","confirmation_id",_linked("task_id","tasks",_APPROVAL)
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.confirmation_id,%(mid)s,'task_confirmation')",
        ("task_id","task_version","report_id","source_turn_id","approval_turn_id","event_id")),
    _surface("task_agent_completion","task_agent_completions","completion_id",
        _in("task_id","tasks")+" OR workflow_retention_dependency(a.user_id,a.instance_id,a.completion_id,%(mid)s,'task_agent_completion')",
        ("task_id","task_version","operation_id","claim_generation","run_id","step_event_id","event_id")),
    _surface("task_research_completion","task_research_completions","completion_id",
        _in("task_id","tasks")+" OR workflow_retention_dependency(a.user_id,a.instance_id,a.completion_id,%(mid)s,'task_research_completion')",
        ("task_id","task_version","operation_id","claim_generation","event_id")),
    _surface("task_priority","task_priority_rules","priority_id",_linked("task_id","tasks",_APPROVAL),
        ("task_id","other_task_id","task_version","source_turn_id","approval_turn_id","event_id")),
    _surface("variant","personalized_procedures","variant_id",_in("variant_id","variants"),
        ("template_id","goal_id","strategy_id","current_revision","suitability_status","updated_at")),
    _surface("variant_revision","personalized_procedure_revisions","variant_id",_linked("variant_id","variants",_APPROVAL),
        ("template_id","template_version","source_turn_id","approval_turn_id","event_id"),revision="revision"),
    _surface("template_version","procedure_template_versions","template_id",_APPROVAL,
        ("source_turn_id","approval_turn_id","published_event_id"),revision="version",
        scope="a.source_user_id=%(uid)s AND a.source_instance_id=%(iid)s",basis="PUBLISHER_SOURCE_REVIEW"),
    _surface("run","procedure_runs","run_id",_in("run_id","runs"),
        ("template_id","template_version","variant_id","variant_revision","task_id","version","status","source_turn_id","approval_turn_id")),
    _surface("run_step_event","procedure_run_step_events","step_event_id",_linked("run_id","runs",_APPROVAL)+" OR "+_in("response_id","responses")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.step_event_id,%(mid)s,'run_step_event')",
        ("run_id","run_version","step_version","source_turn_id","approval_turn_id","response_id","event_id","new_status")),
    _surface("procedure_evaluation","procedure_run_evaluations","evaluation_id",
        _in("run_id","runs")+" OR workflow_retention_dependency(a.user_id,a.instance_id,a.evaluation_id,%(mid)s,'procedure_evaluation')",
        ("run_id","run_version","evaluation_revision","source_turn_id","event_id","outcome")),
    _surface("procedure_proposal","procedure_adaptation_proposals","proposal_id",
        _in("run_id","runs")+" OR workflow_retention_dependency(a.user_id,a.instance_id,a.proposal_id,%(mid)s,'procedure_proposal')",
        ("run_id","evaluation_id","variant_id","expected_revision","source_turn_id","event_id")),
    _surface("adaptation_decision","procedure_adaptation_decisions","proposal_id",
        _in("variant_id","variants")+" OR workflow_retention_dependency(a.user_id,a.instance_id,a.proposal_id,%(mid)s,'adaptation_decision')",
        ("variant_id","applied_revision","decision","source_turn_id","approval_turn_id","event_id")),
    _surface("strategy_effectiveness","goal_strategy_effectiveness_reviews","review_id",
        _in("goal_id","goals")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'strategy_effectiveness')",
        ("goal_id","selection_id","outcome_assessment_id","source_turn_id","approval_turn_id","event_id")),
    _surface("goal_learning","goal_learning_reviews","learning_id",
        _in("goal_id","goals")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.learning_id,%(mid)s,'goal_learning')",
        ("goal_id","selection_id","review_revision","decision","source_turn_id","approval_turn_id","event_id")),
    _surface("goal_contribution","goal_contribution_reviews","review_id",
        _in("parent_goal_id","goals")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'goal_contribution')",
        ("parent_goal_id","child_goal_id","review_revision","decision","source_turn_id","approval_turn_id","event_id")),
    _surface("goal_plan","goal_plan_reviews","review_id",
        _in("goal_id","goals")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'goal_plan')",
        ("goal_id","goal_version","review_revision","decision","source_turn_id","approval_turn_id","event_id")),
    _surface("research_suitability","goal_research_suitability_reviews","review_id",
        _in("goal_id","goals")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'research_suitability')",
        ("goal_id","strategy_id","review_revision","decision","source_turn_id","approval_turn_id","event_id")),
    _surface("procedure_contribution","procedure_contribution_reviews","review_id",
        _in("goal_id","goals")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.review_id,%(mid)s,'procedure_contribution')",
        ("goal_id","variant_id","variant_revision","review_revision","decision","source_turn_id","approval_turn_id","event_id")),
    _surface("runtime_branch","procedure_runtime_branch_decisions","decision_id",
        _in("run_id","runs")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.decision_id,%(mid)s,'runtime_branch')",
        ("run_id","run_version","revision","decision","source_turn_id","approval_turn_id","event_id")),
    _surface("template_publication","procedure_template_versions","published_event_id",
        "workflow_retention_dependency(a.source_user_id,a.source_instance_id,a.published_event_id,%(mid)s,'template_publication')",
        ("template_id","version","published_event_id","source_turn_id","approval_turn_id"),
        scope="a.source_user_id=%(uid)s AND a.source_instance_id=%(iid)s",basis="PUBLISHER_SOURCE_REVIEW"),
    _surface("agent_authorization","procedure_agent_operation_authorizations","operation_id",
        _linked("run_id","runs",_APPROVAL)+" OR "+_in("task_id","tasks")
        +" OR workflow_retention_dependency(a.user_id,a.instance_id,a.operation_id,%(mid)s,'agent_authorization')",
        ("run_id","task_id","run_version","step_version","task_version","state","authorization_event_id","result_event_id")),
    _surface("journal_event","events","event_id",_in("event_id","journal"),
        ("stream_id","stream_sequence","schema_version","correlation_id","causation_id","recorded_at","memory_replay_state","memory_payload_state")),
    _surface("delivery","event_deliveries","delivery_id",_in("event_id","journal"),
        ("event_id","status","attempt_count","claim_generation","lease_until","processed_at","updated_at"),
        scope="true"),
    _surface("outbox","outbox","outbox_id",_in("event_id","journal"),
        ("event_id","dispatched_at","retired_at","retirement_disposition_ref"),scope="true"),
    _surface("receipt","command_receipts","receipt_id",_in("event_id","journal"),
        ("event_id","memory_replay_state"),basis="LINKED_EVENT_REVIEW"),
    _surface("operation","operations","operation_id",_in("operation_id","operation_roots"),
        ("task_id","status","version","effect_status","claim_generation","lease_until","updated_at")),
    _surface("diagnostic","collected_diagnostics","record_id",_in("turn_id","roots")+" OR "+_in("response_id","responses")+
        " OR "+_in("event_id","journal")+" OR "+_in("operation_id","operation_roots")+" OR a.source_id=%(mid)s",
        ("turn_id","response_id","event_id","operation_id","recorded_at","expires_at")),
    _surface("model_dispatch","model_dispatches","dispatch_id",
        f"(a.source_kind='TURN' AND {_in('source_id','roots')}) OR (a.source_kind='OPERATION' AND {_in('source_id','operation_roots')}) OR "+_in("owner_result_id","responses"),
        ("source_id","status","claim_generation","owner_result_id","owner_committed_at","finished_at")),
)
# Count-only uncertainties intentionally exclude sensitive key identities.
# Even zero observed rows cannot establish dependency closure.
_COUNTS=(
    ("MEMORY","other_same_slot_records_not_semantic_search","memory_records","a.memory_id<>%(mid)s AND "+_SLOT),
    ("CONVERSATION","broad_or_legacy_response_lineage","conversation_response_lineage","a.historical_revision IS NOT NULL OR a.legacy_unbound"),
    ("CONVERSATION","legacy_raw_lineage","conversation_response_raw_lineage","a.legacy_unbound"),
    ("RELATIONSHIP","preference_slots_without_opaque_id","relationship_preferences",_TURN),
    ("RUNTIME","scope_pending_operations_not_attributed","operations",
        "a.status IN ('QUEUED','RUNNING','RETRY_WAIT','SUSPEND_REQUESTED','SUSPENDED','CANCEL_REQUESTED')"),
)
# Fixed residual obligations are not observed copies and cannot be waived
# by a zero count, review receipt, or no-copy operator attestation.
UNRESOLVED={
    "MEMORY":["SEMANTIC_UNLINKED_AND_TRANSITIVE_COPIES","ENTITY_OWNER_AUTHORITY"],
    "CONVERSATION":["LEGACY_AND_NESTED_LINEAGE","SHARED_RAW_AND_DELIVERED_CONTENT"],
    "COGNITION":["UNREPRESENTED_REFLECTION_EXPECTATION_AND_LATE_INFERENCE"],
    "EMOTION":["AGGREGATE_REAPPRAISAL_AND_LATE_OBSERVER_COMMIT"],
    "RELATIONSHIP":["AGGREGATE_REAPPRAISAL_AND_SENSITIVE_SLOT_KEYS"],
    "GOAL":["TRANSITIVE_GOAL_EVIDENCE_OUTSIDE_HIERARCHY_AND_APPROVED_STATE"],
    "TASK":["UNREPRESENTED_TASK_DEPENDENCIES_AND_EXECUTION_STATE"],
    "PROCEDURE":["SHARED_PUBLISHER_CONSUMER_AND_VARIANT_LINEAGE"],
    "RUNTIME":["UNKNOWN_PAYLOAD_FIELDS_OPERATION_RESULTS_AUDIO_DIAGNOSTICS"],
    "EXTERNAL":["PROVIDER_EXPORT_INDEX_BACKUP_WAL_AND_RESTORE_EVIDENCE_UNVERIFIED"],
}


def inventory(cur,auth,target):
    params=dict(uid=auth.user_id,iid=auth.instance_id,mid=target.memory_id)
    # Combine the fixed uncertainty projections with the exact identities in
    # one statement too, so no READ COMMITTED split snapshot is certified.
    query=(_CTES+""" SELECT
       (SELECT coalesce(jsonb_agg(to_jsonb(x) ORDER BY surface,object_id,revision,related_id),'[]'::jsonb)
        FROM (SELECT * FROM ("""+ " UNION ALL ".join("("+q+" LIMIT 257)" for q in _SURFACES)+
       """) all_rows ORDER BY surface,object_id,revision,related_id LIMIT 257) x) AS objects,
       (SELECT coalesce(jsonb_agg(to_jsonb(c) ORDER BY owner,uncertainty),'[]'::jsonb)
        FROM ("""+ " UNION ALL ".join(
        f"""SELECT '{owner}' AS owner,'{name}' AS uncertainty,count(*) AS observed FROM (
            SELECT 1 FROM {table} a WHERE {_SCOPE} AND ({condition}) LIMIT 257) q"""
        for owner,name,table,condition in _COUNTS)+""") c) AS uncertainties""")
    cur.execute(query,params)
    snapshot=cur.fetchone()
    rows=snapshot["objects"]
    if len(rows)>LIMIT:
        raise VersionConflict("cross-owner inventory identity bound reached")
    if len([r for r in rows if r["surface"]=="source_turn"]) not in range(1,129):
        raise VersionConflict("cross-owner source anchors unavailable or exceed bound")
    for surface in OWNER_SURFACES["EXTERNAL"]:
        rows.append(dict(surface=surface,object_id=str(target.memory_id),revision=None,related_id=None,
                         basis="EXTERNAL_OBLIGATION_NOT_OBSERVED_COPY",metadata={}))
    if len(rows)>LIMIT:
        raise VersionConflict("cross-owner inventory including obligations exceeds bound")
    grouped={owner:[] for owner in OWNERS}
    keys=set()
    for row in rows:
        identity=DependencyIdentity(surface=row["surface"],object_id=row["object_id"],
            revision=row["revision"],related_id=row["related_id"])
        if identity.key() in keys:
            raise VersionConflict("cross-owner dependency identity ambiguous")
        keys.add(identity.key())
        # Return only opaque identity and basis, not private metadata. The
        # fixed metadata projection is pinned within the digest.
        grouped[SURFACE_OWNER[identity.surface]].append({
            "identity":identity.model_dump(mode="json"),"basis":row["basis"]})
    for entries in grouped.values():
        entries.sort(key=lambda r:DependencyIdentity.model_validate(r["identity"]).key())
    evidence=sorted(rows,key=lambda r:(r["surface"],str(r["object_id"]),r["revision"] or 0,str(r["related_id"] or "")))
    uncertainty=snapshot["uncertainties"]
    return grouped,uncertainty,metadata_digest({"domain":"memory.cross_owner.inventory.v1",
        "target":target.model_dump(mode="json"),"objects":evidence,"uncertainties":uncertainty,
        "unresolved":UNRESOLVED})
