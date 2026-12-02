-- Cognitive discovery is a tentative Goal candidate, not an accepted
-- reflection, commitment, or autonomous execution grant.
ALTER TABLE cognitive_reflections ADD CONSTRAINT cognitive_reflection_goal_scope_unique
    UNIQUE(reflection_id,user_id,instance_id,conversation_id);
ALTER TABLE goal_conversation_candidates
    ADD COLUMN cognitive_reflection_id uuid,
    ADD COLUMN cognitive_request_turn_id uuid,
    ADD COLUMN cognitive_source_digest char(64);
ALTER TABLE goal_conversation_candidates
    ADD CONSTRAINT cognitive_goal_reflection_fk
        FOREIGN KEY(cognitive_reflection_id,user_id,instance_id,conversation_id)
        REFERENCES cognitive_reflections(reflection_id,user_id,instance_id,conversation_id),
    ADD CONSTRAINT cognitive_goal_request_fk
        FOREIGN KEY(conversation_id,cognitive_request_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    ADD CONSTRAINT cognitive_goal_origin_check CHECK(
        (cognitive_reflection_id IS NULL AND cognitive_request_turn_id IS NULL
          AND cognitive_source_digest IS NULL)
        OR (cognitive_reflection_id IS NOT NULL AND cognitive_request_turn_id IS NOT NULL
          AND cognitive_source_digest IS NOT NULL AND cognitive_source_digest ~ '^[0-9a-f]{64}$'
          AND related_group_id IS NULL AND contextual_signal_id IS NULL
          AND suggestion_origin_response_id IS NULL AND source_turn_id<>cognitive_request_turn_id
          AND (version<>1 OR (proposal_turn_id=cognitive_request_turn_id
                              AND success_criterion IS NULL)))
    );
CREATE FUNCTION preserve_cognitive_goal_origin() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.cognitive_reflection_id,NEW.cognitive_request_turn_id,NEW.cognitive_source_digest)
        IS DISTINCT FROM
        (OLD.cognitive_reflection_id,OLD.cognitive_request_turn_id,OLD.cognitive_source_digest)
    THEN
        RAISE EXCEPTION 'cognitive Goal candidate origin is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_cognitive_goal_origin
    BEFORE UPDATE ON goal_conversation_candidates
    FOR EACH ROW EXECUTE FUNCTION preserve_cognitive_goal_origin();
