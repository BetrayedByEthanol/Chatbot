-- Do not reactivate or revise the target of an immutable pending request.
-- The owner request transaction locks memory_records before inserting the
-- request. This defense in depth also covers earlier owner binaries.
-- No existing record is rewritten; a previously inconsistent target
-- requires separately reviewed remediation, not guessed erasure.
CREATE FUNCTION fence_pending_memory_erasure_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.memory_id,NEW.user_id,NEW.instance_id,NEW.version,NEW.record_status,
        NEW.memory_kind,NEW.subject_key,NEW.predicate_key,NEW.value_text,NEW.confidence,
        NEW.source_conversation_id,NEW.source_turn_id,NEW.source_turn_at,NEW.source_quote,NEW.source_id)
       IS DISTINCT FROM
       (OLD.memory_id,OLD.user_id,OLD.instance_id,OLD.version,OLD.record_status,
        OLD.memory_kind,OLD.subject_key,OLD.predicate_key,OLD.value_text,OLD.confidence,
        OLD.source_conversation_id,OLD.source_turn_id,OLD.source_turn_at,OLD.source_quote,OLD.source_id)
       AND EXISTS(SELECT 1 FROM memory_erasure_requests e
                  WHERE e.user_id=OLD.user_id AND e.instance_id=OLD.instance_id
                    AND e.memory_id=OLD.memory_id) THEN
        RAISE EXCEPTION 'pending memory erasure identity or revision cannot change';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER fence_pending_memory_erasure_revision BEFORE UPDATE ON memory_records
    FOR EACH ROW EXECUTE FUNCTION fence_pending_memory_erasure_revision();
