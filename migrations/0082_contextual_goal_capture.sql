-- P3-F2.2b.1: exact Conversation-owned objective/reference pins.
-- These are provenance of a draft, not Goal authority or model commands.
ALTER TABLE goal_conversation_candidates
    ADD COLUMN contextual_signal_id uuid,
    ADD COLUMN contextual_reference_signal_id uuid,
    ADD COLUMN contextual_request_turn_id uuid;
ALTER TABLE goal_conversation_candidates
    ADD CONSTRAINT contextual_goal_signal_fk
        FOREIGN KEY(conversation_id,contextual_signal_id,user_id,instance_id)
        REFERENCES conversation_intent_signals(conversation_id,signal_id,user_id,instance_id),
    ADD CONSTRAINT contextual_goal_reference_fk
        FOREIGN KEY(conversation_id,contextual_reference_signal_id,user_id,instance_id)
        REFERENCES conversation_intent_signals(conversation_id,signal_id,user_id,instance_id),
    ADD CONSTRAINT contextual_goal_request_fk
        FOREIGN KEY(conversation_id,contextual_request_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    ADD CONSTRAINT contextual_goal_origin_check CHECK(
        (contextual_signal_id IS NULL AND contextual_reference_signal_id IS NULL
          AND contextual_request_turn_id IS NULL)
        OR (contextual_signal_id IS NOT NULL AND contextual_reference_signal_id IS NOT NULL
          AND contextual_request_turn_id IS NOT NULL AND related_group_id IS NULL
          AND source_turn_id<>contextual_request_turn_id)
    );
CREATE FUNCTION preserve_contextual_goal_origin() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.contextual_signal_id,NEW.contextual_reference_signal_id,NEW.contextual_request_turn_id)
        IS DISTINCT FROM
        (OLD.contextual_signal_id,OLD.contextual_reference_signal_id,OLD.contextual_request_turn_id)
    THEN
        RAISE EXCEPTION 'contextual Goal candidate origin is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_contextual_goal_origin
    BEFORE UPDATE ON goal_conversation_candidates
    FOR EACH ROW EXECUTE FUNCTION preserve_contextual_goal_origin();
