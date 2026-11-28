-- P2-F2.5: versioned Relationship suitability, never a saved preference.
-- No backfill. New owner revisions may inspect eligible pre-existing feedback.
ALTER TABLE relationship_approach_feedback
    ADD UNIQUE(feedback_turn_id,user_id,instance_id);
CREATE INDEX relationship_approach_feedback_target_idx
    ON relationship_approach_feedback(user_id,instance_id,reset_generation,reported_target,recorded_at DESC,feedback_turn_id)
    WHERE attribution_status IN ('ATTRIBUTED','CONTRADICTORY');

CREATE TABLE relationship_approach_suitability_revisions (
    revision_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    reset_generation bigint NOT NULL CHECK(reset_generation>=0),
    control_version bigint NOT NULL CHECK(control_version>=1),
    context_digest text NOT NULL CHECK(context_digest ~ '^[0-9a-f]{64}$'),
    request_kind text NOT NULL CHECK(request_kind IN ('EXPLANATION_REQUEST','HOW_TO_REQUEST')),
    target text NOT NULL CHECK(target IN ('RESPONSE_LENGTH','RESPONSE_STRUCTURE')),
    version bigint NOT NULL CHECK(version>=1),
    method_version integer NOT NULL CHECK(method_version=1),
    choice text CHECK(choice IN ('SHORT','MEDIUM','LONG','NUMBERED_LIST','NO_NUMBERED_LIST')),
    newest_feedback_id uuid NOT NULL,
    second_feedback_id uuid,
    newest_feedback_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(revision_id,user_id,instance_id),
    UNIQUE(user_id,instance_id,reset_generation,context_digest,target,version),
    CHECK(second_feedback_id IS NULL OR second_feedback_id<>newest_feedback_id),
    CHECK(choice IS NULL OR (second_feedback_id IS NOT NULL AND
        ((target='RESPONSE_LENGTH' AND choice IN ('SHORT','MEDIUM','LONG'))
        OR (target='RESPONSE_STRUCTURE' AND choice IN ('NUMBERED_LIST','NO_NUMBERED_LIST'))))),
    FOREIGN KEY(user_id,instance_id)
        REFERENCES predictive_learning_controls(user_id,instance_id),
    FOREIGN KEY(newest_feedback_id,user_id,instance_id)
        REFERENCES relationship_approach_feedback(feedback_turn_id,user_id,instance_id),
    FOREIGN KEY(second_feedback_id,user_id,instance_id)
        REFERENCES relationship_approach_feedback(feedback_turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX relationship_approach_suitability_recent_idx
    ON relationship_approach_suitability_revisions(user_id,instance_id,created_at DESC,revision_id);
CREATE TRIGGER immutable_approach_suitability_revision
    BEFORE UPDATE OR DELETE ON relationship_approach_suitability_revisions
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

-- Exact explicit correction is a read barrier, not a new inference or a
-- positive learning input. NULL context = explicit global length boundary.
CREATE TABLE relationship_approach_corrections (
    source_turn_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    source_event_id uuid NOT NULL UNIQUE,
    response_id uuid,
    context_digest text CHECK(context_digest ~ '^[0-9a-f]{64}
    target text NOT NULL CHECK(target IN ('RESPONSE_LENGTH','RESPONSE_STRUCTURE','ALL')),
    source_at timestamptz NOT NULL,
    requires_fresh_pair boolean NOT NULL,
    CHECK((context_digest IS NULL)=(target='ALL')),
    CHECK((response_id IS NULL)=(target='ALL')),
    FOREIGN KEY(response_id,user_id,instance_id)
        REFERENCES conversation_responses(response_id,user_id,instance_id),
    FOREIGN KEY(conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX relationship_approach_correction_scope_idx
    ON relationship_approach_corrections(user_id,instance_id,context_digest,target,source_at DESC);
CREATE CONSTRAINT TRIGGER historical_recall_approach_correction_changed
    AFTER INSERT OR UPDATE OR DELETE ON relationship_approach_corrections
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bump_historical_recall_revision();

-- An active revision pins BOTH exact attributed reports and their original
-- delivered observations. No re-evaluation from model-authored text.
CREATE FUNCTION approach_suitability_basis_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM relationship_approach_suitability_revisions s
        JOIN current_relationship_approach_feedback a ON a.feedback_turn_id=s.newest_feedback_id
          AND a.user_id=s.user_id AND a.instance_id=s.instance_id
        JOIN current_relationship_approach_feedback b ON b.feedback_turn_id=s.second_feedback_id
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

CREATE FUNCTION approach_suitability_usable(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM relationship_approach_suitability_revisions s
        JOIN predictive_learning_controls c ON c.user_id=s.user_id AND c.instance_id=s.instance_id
          AND c.learning_enabled AND c.reset_generation=s.reset_generation
        WHERE s.revision_id=rid AND s.user_id=uid AND s.instance_id=iid
          AND s.choice IS NOT NULL AND s.expires_at>clock_timestamp()
          AND NOT EXISTS (SELECT 1 FROM relationship_approach_suitability_revisions newer
              WHERE newer.user_id=s.user_id AND newer.instance_id=s.instance_id
                AND newer.reset_generation=s.reset_generation AND newer.context_digest=s.context_digest
                AND newer.target=s.target AND newer.version>s.version)
          -- Conservative: any explicit active length preference suppresses
          -- both pilot hints, even if its own evidence is being reviewed.
          AND NOT EXISTS (SELECT 1 FROM relationship_preferences p
              WHERE p.user_id=s.user_id AND p.instance_id=s.instance_id
                AND p.preference_key='RESPONSE_LENGTH' AND p.status='ACTIVE')
          AND NOT EXISTS (SELECT 1 FROM relationship_approach_corrections n
              WHERE n.user_id=s.user_id AND n.instance_id=s.instance_id
                AND (n.target='ALL' OR (n.target=s.target AND n.context_digest=s.context_digest))
                AND n.source_at>CASE WHEN n.requires_fresh_pair
                    THEN s.expires_at-interval '720 hours' ELSE s.newest_feedback_at END)
          AND approach_suitability_basis_current(uid,iid,s.revision_id)
    )
$$;

CREATE FUNCTION approach_projection_current(
    uid uuid,iid uuid,ver bigint,gen bigint,ids uuid[],rid uuid,tid uuid
) RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM relationship_approach_suitability_revisions s
        JOIN conversation_turns t ON t.turn_id=tid AND t.user_id=s.user_id AND t.instance_id=s.instance_id
        JOIN predictive_input_admissions a ON a.turn_id=t.turn_id AND a.user_id=t.user_id
          AND a.instance_id=t.instance_id AND a.source_event_id=t.source_input_event_id
        JOIN conversation_approach_observations oa ON oa.response_id=(
             SELECT f.response_id FROM relationship_approach_feedback f
             WHERE f.feedback_turn_id=s.newest_feedback_id AND f.user_id=s.user_id AND f.instance_id=s.instance_id)
          AND oa.user_id=s.user_id AND oa.instance_id=s.instance_id
        JOIN conversation_approach_observations ob ON ob.response_id=(
             SELECT f.response_id FROM relationship_approach_feedback f
             WHERE f.feedback_turn_id=s.second_feedback_id AND f.user_id=s.user_id AND f.instance_id=s.instance_id)
          AND ob.user_id=s.user_id AND ob.instance_id=s.instance_id
        WHERE s.revision_id=rid AND s.user_id=uid AND s.instance_id=iid
          AND s.reset_generation=gen AND a.reset_generation=gen AND a.admitted_control_version=ver
          AND s.created_at<t.created_at
          AND encode(sha256(convert_to(t.input_text,'UTF8')),'hex')=s.context_digest
          AND cardinality(ids)=5
          AND ARRAY[tid,s.newest_feedback_id,s.second_feedback_id,oa.source_turn_id,ob.source_turn_id] <@ ids
          AND predictive_fence_current(uid,iid,ver,gen,ids)
          AND approach_suitability_usable(uid,iid,rid)
    )
$$;

ALTER TABLE conversation_response_lineage
    ADD COLUMN approach_revision_id uuid,
    ADD COLUMN approach_turn_id uuid,
    ADD FOREIGN KEY(approach_revision_id,user_id,instance_id)
        REFERENCES relationship_approach_suitability_revisions(revision_id,user_id,instance_id),
    ADD FOREIGN KEY(approach_turn_id,user_id,instance_id)
        REFERENCES predictive_input_admissions(turn_id,user_id,instance_id),
    ADD CHECK((approach_revision_id IS NULL AND approach_turn_id IS NULL)
        OR (approach_revision_id IS NOT NULL AND approach_turn_id IS NOT NULL
            AND subjective_expectation_id IS NULL AND predictive_control_version IS NOT NULL
            AND NOT presentation_only AND approach_turn_id=ANY(predictive_source_ids)));

CREATE OR REPLACE FUNCTION response_lineage_current(rid uuid,uid uuid,iid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT NOT EXISTS (
        SELECT 1 FROM conversation_response_lineage l
        LEFT JOIN historical_recall_revisions h
          ON h.user_id=l.user_id AND h.instance_id=l.instance_id
        WHERE l.response_id=rid AND l.user_id=uid AND l.instance_id=iid
          AND (l.legacy_unbound
            OR (l.predictive_control_version IS NOT NULL AND NOT predictive_fence_current(
                l.user_id,l.instance_id,l.predictive_control_version,
                l.predictive_reset_generation,l.predictive_source_ids))
            OR (l.subjective_expectation_id IS NOT NULL AND NOT subjective_projection_current(
                l.user_id,l.instance_id,l.predictive_control_version,l.predictive_reset_generation,
                l.predictive_source_ids,l.subjective_expectation_id,l.subjective_outcome_turn_id,
                l.subjective_occasion,l.subjective_intention_id,l.subjective_kind,l.subjective_expires_at))
            OR (l.approach_revision_id IS NOT NULL AND (
                NOT EXISTS (SELECT 1 FROM conversation_responses r WHERE r.response_id=l.response_id
                    AND r.user_id=l.user_id AND r.instance_id=l.instance_id AND r.turn_id=l.approach_turn_id)
                OR NOT approach_projection_current(l.user_id,l.instance_id,l.predictive_control_version,
                    l.predictive_reset_generation,l.predictive_source_ids,l.approach_revision_id,l.approach_turn_id)))
            OR (l.historical_revision IS NOT NULL AND
                (h.revision IS DISTINCT FROM l.historical_revision
                 OR (l.next_expiry IS NOT NULL AND l.next_expiry<=clock_timestamp())))
            OR (cardinality(l.preference_keys)>0 AND l.preference_revisions IS DISTINCT FROM
                (SELECT COALESCE(jsonb_agg(jsonb_build_array(p.preference_key,p.status,p.version)
                                          ORDER BY p.preference_key),'[]'::jsonb)
                 FROM current_relationship_preferences p
                 WHERE p.user_id=l.user_id AND p.instance_id=l.instance_id
                   AND p.scope_key='' AND p.preference_key=ANY(l.preference_keys))))
    ) AND response_raw_lineage_current(rid,uid,iid)
      AND response_entity_lineage_current(rid,uid,iid);
$$;

),
    target text NOT NULL CHECK(target IN ('RESPONSE_LENGTH','RESPONSE_STRUCTURE','ALL')),
    source_at timestamptz NOT NULL,
    requires_fresh_pair boolean NOT NULL,
    CHECK((context_digest IS NULL)=(target='ALL')),
    FOREIGN KEY(conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX relationship_approach_correction_scope_idx
    ON relationship_approach_corrections(user_id,instance_id,context_digest,target,source_at DESC);
CREATE CONSTRAINT TRIGGER historical_recall_approach_correction_changed
    AFTER INSERT OR UPDATE OR DELETE ON relationship_approach_corrections
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bump_historical_recall_revision();

-- An active revision pins BOTH exact attributed reports and their original
-- delivered observations. No re-evaluation from model-authored text.
CREATE FUNCTION approach_suitability_basis_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM relationship_approach_suitability_revisions s
        JOIN current_relationship_approach_feedback a ON a.feedback_turn_id=s.newest_feedback_id
          AND a.user_id=s.user_id AND a.instance_id=s.instance_id
        JOIN current_relationship_approach_feedback b ON b.feedback_turn_id=s.second_feedback_id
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
          AND s.choice IS NOT NULL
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

CREATE FUNCTION approach_suitability_usable(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM relationship_approach_suitability_revisions s
        JOIN predictive_learning_controls c ON c.user_id=s.user_id AND c.instance_id=s.instance_id
          AND c.learning_enabled AND c.reset_generation=s.reset_generation
        WHERE s.revision_id=rid AND s.user_id=uid AND s.instance_id=iid
          AND s.choice IS NOT NULL AND s.expires_at>clock_timestamp()
          AND NOT EXISTS (SELECT 1 FROM relationship_approach_suitability_revisions newer
              WHERE newer.user_id=s.user_id AND newer.instance_id=s.instance_id
                AND newer.reset_generation=s.reset_generation AND newer.context_digest=s.context_digest
                AND newer.target=s.target AND newer.version>s.version)
          -- Conservative: any explicit active length preference suppresses
          -- both pilot hints, even if its own evidence is being reviewed.
          AND NOT EXISTS (SELECT 1 FROM relationship_preferences p
              WHERE p.user_id=s.user_id AND p.instance_id=s.instance_id
                AND p.preference_key='RESPONSE_LENGTH' AND p.status='ACTIVE')
          AND NOT EXISTS (SELECT 1 FROM relationship_approach_corrections n
              WHERE n.user_id=s.user_id AND n.instance_id=s.instance_id
                AND (n.target='ALL' OR (n.target=s.target AND n.context_digest=s.context_digest))
                AND n.source_at>CASE WHEN n.requires_fresh_pair
                    THEN s.expires_at-interval '720 hours' ELSE s.newest_feedback_at END)
          AND approach_suitability_basis_current(uid,iid,s.revision_id)
    )
$$;

CREATE FUNCTION approach_projection_current(
    uid uuid,iid uuid,ver bigint,gen bigint,ids uuid[],rid uuid,tid uuid
) RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM relationship_approach_suitability_revisions s
        JOIN conversation_turns t ON t.turn_id=tid AND t.user_id=s.user_id AND t.instance_id=s.instance_id
        JOIN predictive_input_admissions a ON a.turn_id=t.turn_id AND a.user_id=t.user_id
          AND a.instance_id=t.instance_id AND a.source_event_id=t.source_input_event_id
        JOIN conversation_approach_observations oa ON oa.response_id=(
             SELECT f.response_id FROM relationship_approach_feedback f
             WHERE f.feedback_turn_id=s.newest_feedback_id AND f.user_id=s.user_id AND f.instance_id=s.instance_id)
          AND oa.user_id=s.user_id AND oa.instance_id=s.instance_id
        JOIN conversation_approach_observations ob ON ob.response_id=(
             SELECT f.response_id FROM relationship_approach_feedback f
             WHERE f.feedback_turn_id=s.second_feedback_id AND f.user_id=s.user_id AND f.instance_id=s.instance_id)
          AND ob.user_id=s.user_id AND ob.instance_id=s.instance_id
        WHERE s.revision_id=rid AND s.user_id=uid AND s.instance_id=iid
          AND s.reset_generation=gen AND a.reset_generation=gen AND a.admitted_control_version=ver
          AND s.created_at<t.created_at
          AND encode(sha256(convert_to(t.input_text,'UTF8')),'hex')=s.context_digest
          AND cardinality(ids)=5
          AND ARRAY[tid,s.newest_feedback_id,s.second_feedback_id,oa.source_turn_id,ob.source_turn_id] <@ ids
          AND predictive_fence_current(uid,iid,ver,gen,ids)
          AND approach_suitability_usable(uid,iid,rid)
    )
$$;

ALTER TABLE conversation_response_lineage
    ADD COLUMN approach_revision_id uuid,
    ADD COLUMN approach_turn_id uuid,
    ADD FOREIGN KEY(approach_revision_id,user_id,instance_id)
        REFERENCES relationship_approach_suitability_revisions(revision_id,user_id,instance_id),
    ADD FOREIGN KEY(approach_turn_id,user_id,instance_id)
        REFERENCES predictive_input_admissions(turn_id,user_id,instance_id),
    ADD CHECK((approach_revision_id IS NULL AND approach_turn_id IS NULL)
        OR (approach_revision_id IS NOT NULL AND approach_turn_id IS NOT NULL
            AND subjective_expectation_id IS NULL AND predictive_control_version IS NOT NULL
            AND NOT presentation_only AND approach_turn_id=ANY(predictive_source_ids)));

CREATE OR REPLACE FUNCTION response_lineage_current(rid uuid,uid uuid,iid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT NOT EXISTS (
        SELECT 1 FROM conversation_response_lineage l
        LEFT JOIN historical_recall_revisions h
          ON h.user_id=l.user_id AND h.instance_id=l.instance_id
        WHERE l.response_id=rid AND l.user_id=uid AND l.instance_id=iid
          AND (l.legacy_unbound
            OR (l.predictive_control_version IS NOT NULL AND NOT predictive_fence_current(
                l.user_id,l.instance_id,l.predictive_control_version,
                l.predictive_reset_generation,l.predictive_source_ids))
            OR (l.subjective_expectation_id IS NOT NULL AND NOT subjective_projection_current(
                l.user_id,l.instance_id,l.predictive_control_version,l.predictive_reset_generation,
                l.predictive_source_ids,l.subjective_expectation_id,l.subjective_outcome_turn_id,
                l.subjective_occasion,l.subjective_intention_id,l.subjective_kind,l.subjective_expires_at))
            OR (l.approach_revision_id IS NOT NULL AND (
                NOT EXISTS (SELECT 1 FROM conversation_responses r WHERE r.response_id=l.response_id
                    AND r.user_id=l.user_id AND r.instance_id=l.instance_id AND r.turn_id=l.approach_turn_id)
                OR NOT approach_projection_current(l.user_id,l.instance_id,l.predictive_control_version,
                    l.predictive_reset_generation,l.predictive_source_ids,l.approach_revision_id,l.approach_turn_id)))
            OR (l.historical_revision IS NOT NULL AND
                (h.revision IS DISTINCT FROM l.historical_revision
                 OR (l.next_expiry IS NOT NULL AND l.next_expiry<=clock_timestamp())))
            OR (cardinality(l.preference_keys)>0 AND l.preference_revisions IS DISTINCT FROM
                (SELECT COALESCE(jsonb_agg(jsonb_build_array(p.preference_key,p.status,p.version)
                                          ORDER BY p.preference_key),'[]'::jsonb)
                 FROM current_relationship_preferences p
                 WHERE p.user_id=l.user_id AND p.instance_id=l.instance_id
                   AND p.scope_key='' AND p.preference_key=ANY(l.preference_keys))))
    ) AND response_raw_lineage_current(rid,uid,iid)
      AND response_entity_lineage_current(rid,uid,iid);
$$;

