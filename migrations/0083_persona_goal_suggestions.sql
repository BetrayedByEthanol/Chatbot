-- P3-F2.2b.2: model-recommended proposals use the existing Goal candidate
-- lifecycle. An initial offer cannot contain a criterion or activate a Goal.
ALTER TABLE goal_conversation_candidates
    ADD COLUMN suggestion_origin_response_id uuid,
    ADD COLUMN suggestion_signal_id uuid,
    ADD COLUMN suggestion_confidence numeric(4,3);
ALTER TABLE goal_conversation_candidates
    ADD CONSTRAINT suggestion_origin_response_fk
        FOREIGN KEY(suggestion_origin_response_id,user_id,instance_id)
        REFERENCES conversation_responses(response_id,user_id,instance_id)
        DEFERRABLE INITIALLY DEFERRED,
    ADD CONSTRAINT suggestion_origin_signal_fk
        FOREIGN KEY(conversation_id,suggestion_signal_id,user_id,instance_id)
        REFERENCES conversation_intent_signals(conversation_id,signal_id,user_id,instance_id),
    ADD CONSTRAINT persona_goal_suggestion_origin_check CHECK(
        (suggestion_origin_response_id IS NULL AND suggestion_signal_id IS NULL
          AND suggestion_confidence IS NULL)
        OR (suggestion_origin_response_id IS NOT NULL AND suggestion_signal_id IS NOT NULL
          AND suggestion_confidence IS NOT NULL AND suggestion_confidence BETWEEN 0.85 AND 1
          AND related_group_id IS NULL AND contextual_signal_id IS NULL
          AND (version<>1 OR (source_turn_id=proposal_turn_id
             AND suggestion_origin_response_id=proposal_response_id
             AND success_criterion IS NULL)))
    );
CREATE FUNCTION preserve_persona_goal_suggestion_origin() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.suggestion_origin_response_id,NEW.suggestion_signal_id,NEW.suggestion_confidence)
        IS DISTINCT FROM
        (OLD.suggestion_origin_response_id,OLD.suggestion_signal_id,OLD.suggestion_confidence)
    THEN
        RAISE EXCEPTION 'persona Goal suggestion origin is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_persona_goal_suggestion_origin
    BEFORE UPDATE ON goal_conversation_candidates
    FOR EACH ROW EXECUTE FUNCTION preserve_persona_goal_suggestion_origin();
CREATE INDEX recent_persona_goal_suggestion_idx
    ON goal_conversation_candidates(user_id,instance_id,created_at DESC)
    WHERE version=1 AND suggestion_origin_response_id IS NOT NULL;
