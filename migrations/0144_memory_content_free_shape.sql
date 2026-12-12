-- Schema-only compatibility. No existing content is modified; no tombstone
-- can be written by production SQL or an older owner binary. Keep opaque
-- source/identity/event FKs; no slot hash, placeholder content or cascade.
ALTER TABLE memory_records
    ADD COLUMN content_state text NOT NULL DEFAULT 'PRESENT',
    ALTER COLUMN memory_kind DROP NOT NULL,
    ALTER COLUMN subject_key DROP NOT NULL,
    ALTER COLUMN predicate_key DROP NOT NULL,
    ALTER COLUMN value_text DROP NOT NULL,
    ALTER COLUMN confidence DROP NOT NULL,
    ALTER COLUMN epistemic_status DROP NOT NULL,
    ALTER COLUMN privacy_class DROP NOT NULL,
    ALTER COLUMN source_turn_at DROP NOT NULL,
    ALTER COLUMN source_quote DROP NOT NULL,
    ALTER COLUMN source_id DROP NOT NULL,
    ADD CONSTRAINT memory_records_content_shape CHECK(
        (content_state='PRESENT' AND
         memory_kind IS NOT NULL AND
         subject_key IS NOT NULL AND
         predicate_key IS NOT NULL AND
         value_text IS NOT NULL AND
         confidence IS NOT NULL AND
         epistemic_status IS NOT NULL AND
         privacy_class IS NOT NULL AND
         source_turn_at IS NOT NULL AND
         source_quote IS NOT NULL AND
         source_id IS NOT NULL)
        OR (content_state='TOMBSTONE' AND
         memory_kind IS NULL AND
         subject_key IS NULL AND
         predicate_key IS NULL AND
         value_text IS NULL AND
         confidence IS NULL AND
         epistemic_status IS NULL AND
         privacy_class IS NULL AND
         source_turn_at IS NULL AND
         source_quote IS NULL AND
         source_id IS NULL AND record_status='RETRACTED' AND expires_at IS NULL)),
    -- Deliberate activation barrier: a future reviewed migration must
    -- replace this with a separately authorized erasure transition.
    ADD CONSTRAINT memory_records_tombstone_activation_disabled CHECK(content_state='PRESENT');

ALTER TABLE memory_revisions
    ADD COLUMN content_state text NOT NULL DEFAULT 'PRESENT',
    ALTER COLUMN value_text DROP NOT NULL,
    ALTER COLUMN confidence DROP NOT NULL,
    ALTER COLUMN source_turn_at DROP NOT NULL,
    ALTER COLUMN source_quote DROP NOT NULL,
    ALTER COLUMN source_id DROP NOT NULL,
    ADD CONSTRAINT memory_revisions_content_shape CHECK(
        (content_state='PRESENT' AND
         value_text IS NOT NULL AND
         confidence IS NOT NULL AND
         source_turn_at IS NOT NULL AND
         source_quote IS NOT NULL AND
         source_id IS NOT NULL)
        OR (content_state='TOMBSTONE' AND
         value_text IS NULL AND
         confidence IS NULL AND
         source_turn_at IS NULL AND
         source_quote IS NULL AND
         source_id IS NULL)),
    -- Deliberate activation barrier: a future reviewed migration must
    -- replace this with a separately authorized erasure transition.
    ADD CONSTRAINT memory_revisions_tombstone_activation_disabled CHECK(content_state='PRESENT');

-- Existing UNIQUE (scope,kind,subject,predicate) remains the exact live
-- slot arbiter, including ordinary retracted and prepared records. NULL
-- keys of a future tombstone will not occupy a semantic slot.
CREATE FUNCTION protect_content_free_memory_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.content_state='TOMBSTONE' THEN
        RAISE EXCEPTION 'content-free Memory identity or revision is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_content_free_memory_record
    BEFORE UPDATE OR DELETE ON memory_records FOR EACH ROW
    EXECUTE FUNCTION protect_content_free_memory_identity();
CREATE TRIGGER immutable_content_free_memory_revision
    BEFORE UPDATE OR DELETE ON memory_revisions FOR EACH ROW
    EXECUTE FUNCTION protect_content_free_memory_identity();

-- Existing late linked-copy fence is also an identity boundary. A
-- future tombstone must never acquire or relink content-bearing copies.
-- In this increment every existing prepared identity remains frozen.
CREATE OR REPLACE FUNCTION require_unprepared_memory_copy(uid uuid,iid uuid,mid uuid)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF mid IS NULL THEN
        RETURN;
    END IF;
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=uid AND instance_id=iid FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Memory copy scope unavailable';
    END IF;
    IF EXISTS(SELECT 1 FROM memory_erasure_preparations p
              WHERE p.user_id=uid AND p.instance_id=iid AND p.memory_id=mid) THEN
        RAISE EXCEPTION 'prepared Memory copy is frozen pending erasure review';
    END IF;
    IF EXISTS(SELECT 1 FROM memory_records m
              WHERE m.user_id=uid AND m.instance_id=iid AND m.memory_id=mid
                AND m.content_state='TOMBSTONE') THEN
        RAISE EXCEPTION 'content-free Memory identity cannot receive or change linked copies';
    END IF;
END $$;
