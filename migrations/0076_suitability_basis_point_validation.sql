-- P2-F3.4a: prevent the planner from flattening BOTH deeply nested
-- feedback evidence views into one combinatorial join. Each scoped
-- feedback lookup is bound to the exact immutable revision's ID before
-- the two results are combined. These MATERIALIZED CTEs are statement
-- local, not cached eligibility, persistent copies, or a new trust source.
-- Keep all existing current-feedback checks and comparison predicates,
-- function volatility/signature and caller lock/late-validation order.
CREATE OR REPLACE FUNCTION approach_suitability_basis_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    WITH pinned AS MATERIALIZED (
        SELECT s.* FROM relationship_approach_suitability_revisions s
        WHERE s.revision_id=rid AND s.user_id=uid AND s.instance_id=iid
    ), newest AS MATERIALIZED (
        SELECT f.* FROM current_relationship_approach_feedback f
        WHERE f.user_id=uid AND f.instance_id=iid
          AND f.feedback_turn_id=(SELECT newest_feedback_id FROM pinned)
    ), second AS MATERIALIZED (
        SELECT f.* FROM current_relationship_approach_feedback f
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
