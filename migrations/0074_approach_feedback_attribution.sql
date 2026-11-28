-- P2-F2.4: immutable Relationship-owned attribution of explicit later
-- user reports to an exact delivered observation; no suitability state.
ALTER TABLE conversation_approach_observations
    ADD UNIQUE(response_id,user_id,instance_id,conversation_id);

CREATE TABLE relationship_approach_feedback (
    feedback_turn_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    response_id uuid NOT NULL UNIQUE,
    feedback_event_id uuid NOT NULL UNIQUE,
    attribution_event_id uuid NOT NULL UNIQUE,
    control_version bigint NOT NULL CHECK(control_version>=1),
    reset_generation bigint NOT NULL CHECK(reset_generation>=0),
    method_version integer NOT NULL CHECK(method_version=1),
    reported_target text NOT NULL CHECK(reported_target IN (
        'RESPONSE_LENGTH','RESPONSE_STRUCTURE','CONTENT_ACCURACY','TASK_OUTCOME','UNKNOWN')),
    attribution_status text NOT NULL CHECK(attribution_status IN (
        'ATTRIBUTED','UNKNOWN','CONTRADICTORY')),
    outcome text NOT NULL CHECK(outcome IN ('POSITIVE','NEGATIVE','UNKNOWN','CONTRADICTORY')),
    direction text NOT NULL CHECK(direction IN ('SHORTER','LONGER','NONE')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK(
        (attribution_status='ATTRIBUTED' AND reported_target<>'UNKNOWN'
          AND outcome IN ('POSITIVE','NEGATIVE'))
        OR (attribution_status='UNKNOWN' AND outcome='UNKNOWN')
        OR (attribution_status='CONTRADICTORY' AND outcome='CONTRADICTORY'
            AND reported_target='RESPONSE_LENGTH')
    ),
    CHECK(direction='NONE' OR (attribution_status='ATTRIBUTED'
          AND reported_target='RESPONSE_LENGTH' AND outcome='NEGATIVE')),
    FOREIGN KEY(response_id,user_id,instance_id,conversation_id)
        REFERENCES conversation_approach_observations(response_id,user_id,instance_id,conversation_id),
    FOREIGN KEY(conversation_id,feedback_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(feedback_turn_id,user_id,instance_id)
        REFERENCES predictive_input_admissions(turn_id,user_id,instance_id),
    FOREIGN KEY(feedback_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(attribution_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX relationship_approach_feedback_scope_idx
    ON relationship_approach_feedback(user_id,instance_id,reset_generation,recorded_at DESC);
CREATE TRIGGER immutable_relationship_approach_feedback
    BEFORE UPDATE OR DELETE ON relationship_approach_feedback
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

-- Exact local adjacency, not nearest semantic similarity or global recency.
-- Both input and response were admitted live; the existing current observation
-- view verifies the delivery event, final text digest and source eligibility.
-- No stored text is returned. This view alone is not write authority.
CREATE VIEW current_approach_feedback_context AS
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
    JOIN current_delivered_approach_evidence o ON o.response_id=r.response_id
      AND o.user_id=r.user_id AND o.instance_id=r.instance_id
      AND o.conversation_id=r.conversation_id AND o.source_turn_id=original.turn_id
      AND o.reset_generation=a.reset_generation AND o.observed_at<t.created_at
    WHERE predictive_sources_current(t.user_id,t.instance_id,a.reset_generation,ARRAY[t.turn_id])
      AND NOT EXISTS (
          SELECT 1 FROM conversation_assistant_followups f
          WHERE f.user_id=t.user_id AND f.instance_id=t.instance_id
            AND f.conversation_id=t.conversation_id
            AND f.delivered_at>=r.delivered_at AND f.delivered_at<=t.created_at
      );

-- Current-only inspection of admitted records, not an adaptation projection.
-- Re-enable may expose still-eligible current-generation historical evidence.
-- New admissions, unlike reads, require the exact current feedback version.
CREATE VIEW current_relationship_approach_feedback AS
    SELECT f.*,c.source_turn_id,c.delivery_event_id,c.approach_method_version,
           c.origin,c.request_kind,c.length_band,c.structure,c.character_count
    FROM relationship_approach_feedback f
    JOIN current_approach_feedback_context c ON c.feedback_turn_id=f.feedback_turn_id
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
      AND e.payload->>'epistemic_status'='USER_REPORTED';
