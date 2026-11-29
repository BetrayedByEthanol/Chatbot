-- P2-F3.4b: bounded read of ONE already-attributed feedback record.
-- Keep canonical views (0074/0075) unchanged for admission/inspection
-- and as the equivalence reference. The point path uses the same joins,
-- attribution event and source/delivery predicates, with exact scoped
-- pins before the independent materialized stages. No cached evidence,
-- persistence, weaker volatility or caller fence changes.
CREATE FUNCTION approach_feedback_point_current(uid uuid,iid uuid,fid uuid)
RETURNS SETOF current_relationship_approach_feedback LANGUAGE sql AS $$
    WITH pinned_feedback AS MATERIALIZED (
        SELECT f.* FROM relationship_approach_feedback f
        WHERE f.user_id=uid AND f.instance_id=iid AND f.feedback_turn_id=fid
    ), delivered AS MATERIALIZED (
        SELECT o.* FROM current_delivered_approach_evidence o
        WHERE o.user_id=uid AND o.instance_id=iid
          AND o.response_id=(SELECT response_id FROM pinned_feedback)
    ), feedback_context AS MATERIALIZED (
        SELECT o.response_id,o.user_id,o.instance_id,o.conversation_id,o.source_turn_id,
               o.delivery_event_id,o.method_version AS approach_method_version,
               o.origin,o.request_kind,o.length_band,o.structure,o.character_count,
               t.turn_id AS feedback_turn_id,a.source_event_id AS feedback_event_id,
               a.admitted_control_version AS feedback_control_version,
               a.reset_generation,c.version AS current_control_version
        FROM conversation_turns t
        JOIN predictive_input_admissions a ON a.turn_id=t.turn_id
          AND a.user_id=t.user_id AND a.instance_id=t.instance_id
          AND a.source_event_id=t.source_input_event_id
        JOIN predictive_learning_controls c ON c.user_id=t.user_id AND c.instance_id=t.instance_id
          AND c.learning_enabled AND c.reset_generation=a.reset_generation
        JOIN conversation_turns original ON original.conversation_id=t.conversation_id
          AND original.user_id=t.user_id AND original.instance_id=t.instance_id
          AND original.sequence=t.sequence-1 AND original.selection_generation=t.selection_generation
        JOIN conversation_responses r ON r.turn_id=original.turn_id
          AND r.conversation_id=t.conversation_id AND r.user_id=t.user_id AND r.instance_id=t.instance_id
          AND r.selection_generation=t.selection_generation AND r.delivered_at<t.created_at
        JOIN delivered o ON o.response_id=r.response_id
          AND o.user_id=r.user_id AND o.instance_id=r.instance_id
          AND o.conversation_id=r.conversation_id AND o.source_turn_id=original.turn_id
          AND o.reset_generation=a.reset_generation AND o.observed_at<t.created_at
        WHERE t.user_id=uid AND t.instance_id=iid AND t.turn_id=fid
          AND predictive_sources_current(t.user_id,t.instance_id,a.reset_generation,ARRAY[t.turn_id])
          AND NOT EXISTS (
              SELECT 1 FROM conversation_assistant_followups f
              WHERE f.user_id=t.user_id AND f.instance_id=t.instance_id
                AND f.conversation_id=t.conversation_id
                AND f.delivered_at>=r.delivered_at AND f.delivered_at<=t.created_at
          )
    )
    SELECT f.*,c.source_turn_id,c.delivery_event_id,c.approach_method_version,
           c.origin,c.request_kind,c.length_band,c.structure,c.character_count
    FROM pinned_feedback f
    JOIN feedback_context c ON c.feedback_turn_id=f.feedback_turn_id
      AND c.user_id=f.user_id AND c.instance_id=f.instance_id
      AND c.conversation_id=f.conversation_id AND c.response_id=f.response_id
      AND c.feedback_event_id=f.feedback_event_id
      AND c.feedback_control_version=f.control_version AND c.reset_generation=f.reset_generation
    JOIN events e ON e.event_id=f.attribution_event_id
      AND e.user_id=f.user_id AND e.instance_id=f.instance_id
      AND e.event_type='relationship.approach_feedback.recorded.v1'
      AND e.trust_level='TRUSTED_PLATFORM' AND e.causation_id=f.feedback_event_id
      AND e.payload->>'feedback_turn_id'=f.feedback_turn_id::text
      AND e.payload->>'response_id'=f.response_id::text
      AND e.payload->>'reported_target'=f.reported_target
      AND e.payload->>'attribution_status'=f.attribution_status
      AND e.payload->>'outcome'=f.outcome AND e.payload->>'direction'=f.direction
      AND e.payload->>'method_version'=f.method_version::text
      AND e.payload->>'epistemic_status'='USER_REPORTED'
$$;

-- The two exact points remain independent. The existing basis comparison
-- tail and all callers are unchanged; each validation still reads live.
CREATE OR REPLACE FUNCTION approach_suitability_basis_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    WITH pinned AS MATERIALIZED (
        SELECT s.* FROM relationship_approach_suitability_revisions s
        WHERE s.revision_id=rid AND s.user_id=uid AND s.instance_id=iid
    ), newest AS MATERIALIZED (
        SELECT f.* FROM approach_feedback_point_current(uid,iid,
            (SELECT newest_feedback_id FROM pinned)) f
        WHERE f.user_id=uid AND f.instance_id=iid
          AND f.feedback_turn_id=(SELECT newest_feedback_id FROM pinned)
    ), second AS MATERIALIZED (
        SELECT f.* FROM approach_feedback_point_current(uid,iid,
            (SELECT second_feedback_id FROM pinned)) f
        WHERE f.user_id=uid AND f.instance_id=iid
          AND f.feedback_turn_id=(SELECT second_feedback_id FROM pinned)
    )
    SELECT EXISTS (
        SELECT 1 FROM pinned s
        JOIN newest a ON a.feedback_turn_id=s.newest_feedback_id
          AND a.user_id=s.user_id AND a.instance_id=s.instance_id
        JOIN second b ON b.feedback_turn_id=s.second_feedback_id
          AND b.user_id=s.user_id AND b.instance_id=s.instance_id
        JOIN conversation_turns ta ON ta.turn_id=a.source_turn_id
          AND ta.user_id=a.user_id AND ta.instance_id=a.instance_id
        JOIN conversation_turns tb ON tb.turn_id=b.source_turn_id
          AND tb.user_id=b.user_id AND tb.instance_id=b.instance_id
        JOIN conversation_turns fa ON fa.turn_id=a.feedback_turn_id
          AND fa.user_id=a.user_id AND fa.instance_id=a.instance_id
        JOIN conversation_turns fb ON fb.turn_id=b.feedback_turn_id
          AND fb.user_id=b.user_id AND fb.instance_id=b.instance_id
        JOIN conversation_approach_observations oa ON oa.response_id=a.response_id
          AND oa.user_id=a.user_id AND oa.instance_id=a.instance_id
        JOIN conversation_approach_observations ob ON ob.response_id=b.response_id
          AND ob.user_id=b.user_id AND ob.instance_id=b.instance_id
        JOIN events e ON e.event_id=s.event_id AND e.user_id=s.user_id AND e.instance_id=s.instance_id
        WHERE s.revision_id=rid AND s.user_id=uid AND s.instance_id=iid
          AND s.choice IS NOT NULL AND s.expires_at>clock_timestamp()
          AND a.reset_generation=s.reset_generation AND b.reset_generation=s.reset_generation
          AND a.attribution_status='ATTRIBUTED' AND b.attribution_status='ATTRIBUTED'
          AND a.origin='MODEL_FINAL' AND b.origin='MODEL_FINAL'
          AND a.method_version=1 AND b.method_version=1
          AND a.approach_method_version=1 AND b.approach_method_version=1
          AND a.reported_target=s.target AND b.reported_target=s.target
          AND a.request_kind=s.request_kind AND b.request_kind=s.request_kind
          AND a.outcome=b.outcome AND a.direction=b.direction
          AND a.conversation_id<>b.conversation_id AND oa.response_sha256<>ob.response_sha256
          AND encode(sha256(convert_to(ta.input_text,'UTF8')),'hex')=s.context_digest
          AND ta.input_text=tb.input_text
          AND fa.created_at=s.newest_feedback_at AND fb.created_at<=fa.created_at
          AND s.expires_at=LEAST(fa.created_at,fb.created_at)+interval '720 hours'
          AND e.event_type='relationship.approach_suitability.revised.v1'
          AND e.trust_level='TRUSTED_PLATFORM' AND e.payload->>'revision_id'=s.revision_id::text
          AND e.payload->>'version'=s.version::text
          AND e.payload->>'choice'=s.choice
          AND ((s.target='RESPONSE_LENGTH' AND a.length_band=b.length_band
                AND s.choice=CASE WHEN a.outcome='POSITIVE' THEN a.length_band
                    WHEN a.outcome='NEGATIVE' AND a.direction='SHORTER' THEN
                        CASE a.length_band WHEN 'LONG' THEN 'MEDIUM' WHEN 'MEDIUM' THEN 'SHORT' END
                    WHEN a.outcome='NEGATIVE' AND a.direction='LONGER' THEN
                        CASE a.length_band WHEN 'SHORT' THEN 'MEDIUM' WHEN 'MEDIUM' THEN 'LONG' END END)
               OR (s.target='RESPONSE_STRUCTURE' AND a.structure=b.structure
                   AND s.choice=CASE WHEN a.outcome='POSITIVE' AND a.structure<>'UNKNOWN' THEN a.structure
                         WHEN a.outcome='NEGATIVE' AND a.structure='NUMBERED_LIST' THEN 'NO_NUMBERED_LIST' END))
    )
$$;
