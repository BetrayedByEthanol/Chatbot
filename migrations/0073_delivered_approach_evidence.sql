-- P2-F2.3: a capture opportunity is not delivery or learned suitability.
-- Legacy generated and delivered replies are deliberately not backfilled.
ALTER TABLE conversation_responses
    ADD COLUMN approach_capture_origin text
        CHECK (approach_capture_origin IN ('MODEL_FINAL','HOST_ADJUSTED'));

CREATE TABLE conversation_approach_observations (
    response_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    source_event_id uuid NOT NULL,
    delivery_event_id uuid NOT NULL UNIQUE,
    control_version bigint NOT NULL CHECK(control_version>=1),
    reset_generation bigint NOT NULL CHECK(reset_generation>=0),
    method_version integer NOT NULL CHECK(method_version=1),
    origin text NOT NULL CHECK(origin IN ('MODEL_FINAL','HOST_ADJUSTED')),
    request_kind text NOT NULL CHECK(request_kind IN ('EXPLANATION_REQUEST','HOW_TO_REQUEST','UNKNOWN')),
    character_count integer NOT NULL CHECK(character_count BETWEEN 1 AND 12000),
    length_band text NOT NULL CHECK(length_band IN ('SHORT','MEDIUM','LONG')),
    structure text NOT NULL CHECK(structure IN ('NUMBERED_LIST','NO_NUMBERED_LIST','UNKNOWN')),
    response_sha256 text NOT NULL CHECK(response_sha256 ~ '^[0-9a-f]{64}$'),
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK(length_band=CASE WHEN character_count<=240 THEN 'SHORT'
                           WHEN character_count<=800 THEN 'MEDIUM' ELSE 'LONG' END),
    FOREIGN KEY(response_id,user_id,instance_id)
        REFERENCES conversation_responses(response_id,user_id,instance_id),
    FOREIGN KEY(conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(delivery_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(user_id,instance_id)
        REFERENCES predictive_learning_controls(user_id,instance_id)
);
CREATE INDEX conversation_approach_observations_scope_idx
    ON conversation_approach_observations(user_id,instance_id,reset_generation,observed_at DESC);
CREATE TRIGGER immutable_conversation_approach_observation
    BEFORE UPDATE OR DELETE ON conversation_approach_observations
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

-- Current metadata only, not a feedback admission or learning API.
-- Re-enable can restore still-eligible current-generation observations;
-- it cannot restore pre-reset or disabled-period inputs or stale prepared work.
CREATE VIEW current_delivered_approach_evidence AS
    SELECT o.*
    FROM conversation_approach_observations o
    JOIN conversation_responses r ON r.response_id=o.response_id
      AND r.user_id=o.user_id AND r.instance_id=o.instance_id
      AND r.conversation_id=o.conversation_id AND r.turn_id=o.source_turn_id
    JOIN predictive_input_admissions a ON a.turn_id=o.source_turn_id
      AND a.user_id=o.user_id AND a.instance_id=o.instance_id
      AND a.source_event_id=o.source_event_id
      AND a.admitted_control_version=o.control_version AND a.reset_generation=o.reset_generation
    JOIN predictive_learning_controls c ON c.user_id=o.user_id AND c.instance_id=o.instance_id
      AND c.learning_enabled AND c.reset_generation=o.reset_generation
    JOIN conversation_response_raw_lineage raw ON raw.response_id=o.response_id
      AND raw.user_id=o.user_id AND raw.instance_id=o.instance_id
      AND raw.conversation_id=o.conversation_id
    JOIN events e ON e.event_id=o.delivery_event_id AND e.user_id=o.user_id AND e.instance_id=o.instance_id
    WHERE r.delivery_status='DELIVERED' AND r.delivered_at IS NOT NULL
      AND NOT r.knowledge_excerpt AND r.approach_capture_origin=o.origin
      AND raw.reusable AND NOT raw.legacy_unbound AND raw.source_turn_ids=ARRAY[o.source_turn_id]
      AND e.event_type='conversation.response.delivered.v1' AND e.trust_level='AUTHENTICATED_USER'
      AND e.payload->>'response_id'=o.response_id::text AND e.payload->>'turn_id'=o.source_turn_id::text
      AND NOT (e.payload ? 'output_modality')
      AND char_length(r.response_text)=o.character_count
      AND encode(sha256(convert_to(r.response_text,'UTF8')),'hex')=o.response_sha256
      AND NOT EXISTS (SELECT 1 FROM conversation_response_lineage l
          WHERE l.response_id=o.response_id AND l.user_id=o.user_id AND l.instance_id=o.instance_id)
      AND NOT EXISTS (SELECT 1 FROM speech_clips s WHERE s.response_id=o.response_id)
      AND predictive_sources_current(o.user_id,o.instance_id,o.reset_generation,ARRAY[o.source_turn_id])
      AND response_lineage_current(o.response_id,o.user_id,o.instance_id);
