-- Reuse the cognitive Goal candidate. The original ordinary response prefix
-- is part of the exact delivered challenge, not a second dialogue or grant.
-- NULL retains the prior invited-discovery contract.
ALTER TABLE goal_conversation_candidates
    ADD COLUMN cognitive_offer_prefix text;
ALTER TABLE goal_conversation_candidates
    ADD CONSTRAINT proactive_cognitive_offer_check CHECK(
        cognitive_offer_prefix IS NULL OR (
            cognitive_reflection_id IS NOT NULL
            AND char_length(cognitive_offer_prefix) BETWEEN 1 AND 600
            AND char_length(btrim(cognitive_offer_prefix))>0));
CREATE FUNCTION preserve_proactive_cognitive_offer() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.cognitive_offer_prefix IS DISTINCT FROM OLD.cognitive_offer_prefix THEN
        RAISE EXCEPTION 'proactive cognitive Goal offer prefix is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_proactive_cognitive_offer
    BEFORE UPDATE ON goal_conversation_candidates
    FOR EACH ROW EXECUTE FUNCTION preserve_proactive_cognitive_offer();
CREATE INDEX recent_proactive_cognitive_offer_idx
    ON goal_conversation_candidates(user_id,instance_id,created_at DESC)
    WHERE version=1 AND cognitive_offer_prefix IS NOT NULL;
