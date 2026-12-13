-- Reserved content-free audit persistence. No existing row is changed,
-- no policy is approved, and both activation CHECKs forbid live use.
ALTER TABLE command_receipts
    ADD COLUMN memory_replay_state text NOT NULL DEFAULT 'LIVE',
    ALTER COLUMN request_fingerprint DROP NOT NULL,
    ADD CONSTRAINT memory_receipts_replay_shape CHECK (
        (memory_replay_state='LIVE' AND request_fingerprint IS NOT NULL)
        OR (memory_replay_state='RETIRED' AND request_fingerprint IS NULL
            AND command_type IN ('memory.admit.v1','memory.amend.v1','memory.admin.amend.v1')
            AND result_version IS NULL AND result_label IS NULL
            AND (jsonb_typeof(result_json)='object'
                AND result_json ?& ARRAY['memory_id','version','event_id','unchanged','replayed']
                AND (result_json-ARRAY['memory_id','version','event_id','unchanged','replayed'])='{}'::jsonb
                AND jsonb_typeof(result_json->'memory_id')='string'
                AND result_json->>'memory_id' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}
    ADD CONSTRAINT memory_receipts_retirement_activation_disabled CHECK(memory_replay_state='LIVE');

-- The original scoped uniqueness tuple remains reserved, including its
-- exact key. This is NOT a design for erasing a sensitive idempotency key.
-- A future separately reviewed migration must authorize the transition.
CREATE FUNCTION protect_retired_memory_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.memory_replay_state='RETIRED' THEN
            RAISE EXCEPTION 'retired Memory receipt requires an existing live receipt';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.memory_replay_state='RETIRED' THEN
        RAISE EXCEPTION 'retired Memory receipt is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        RETURN OLD;
    END IF;
    IF NEW.memory_replay_state='RETIRED' THEN
        IF (to_jsonb(NEW)-'memory_replay_state'-'request_fingerprint')
            IS DISTINCT FROM (to_jsonb(OLD)-'memory_replay_state'-'request_fingerprint')
            OR NOT EXISTS (
                SELECT 1 FROM memory_erasure_preparations p
                JOIN memory_revisions v ON v.user_id=p.user_id AND v.instance_id=p.instance_id
                  AND v.memory_id=p.memory_id AND v.version<=p.requested_version
                WHERE p.user_id=OLD.user_id AND p.instance_id=OLD.instance_id
                  AND p.memory_id::text=OLD.result_json->>'memory_id'
                  AND v.version::text=OLD.result_json->>'version'
                  AND (OLD.event_id IS NULL OR v.event_id=OLD.event_id)
            ) THEN
            RAISE EXCEPTION 'retired Memory receipt requires unchanged prepared target and metadata';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_retired_memory_receipt
    BEFORE INSERT OR UPDATE OR DELETE ON command_receipts
    FOR EACH ROW EXECUTE FUNCTION protect_retired_memory_receipt();

-- Independent opaque decision mapping: deliberately no FK to the original
-- content-bearing candidate or to a semantic slot. Preparation is retained.
CREATE TABLE memory_candidate_audit (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    origin text NOT NULL CHECK(origin IN ('EXPLICIT_EXTRACTION','REVIEWED_MODEL')),
    candidate_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    source_event_id uuid NOT NULL,
    target_memory_id uuid NOT NULL,
    target_version bigint NOT NULL CHECK(target_version>=1),
    target_revision_event_id uuid NOT NULL,
    status text NOT NULL CHECK(
        (origin='EXPLICIT_EXTRACTION' AND status IN
            ('PENDING','ADMITTED','CORROBORATED','CONFLICT','STALE','APPROVED'))
        OR (origin='REVIEWED_MODEL' AND status='APPROVED')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(origin,candidate_id),
    FOREIGN KEY(user_id,instance_id,target_memory_id)
        REFERENCES memory_erasure_preparations(user_id,instance_id,memory_id),
    FOREIGN KEY(source_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(target_revision_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    CONSTRAINT memory_candidate_audit_activation_disabled CHECK(false)
);
CREATE INDEX memory_candidate_audit_scope_idx
    ON memory_candidate_audit(user_id,instance_id,target_memory_id,origin,candidate_id);
CREATE TRIGGER immutable_memory_candidate_audit BEFORE UPDATE OR DELETE
    ON memory_candidate_audit FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- Future archive admission must exactly match a frozen live decision and
-- revision lineage. No caller-supplied claim, slot or free-form metadata.
CREATE FUNCTION validate_memory_candidate_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM memory_erasure_preparations p
        JOIN memory_revisions v ON v.user_id=p.user_id AND v.instance_id=p.instance_id
            AND v.memory_id=p.memory_id AND v.version=NEW.target_version
        WHERE p.user_id=NEW.user_id AND p.instance_id=NEW.instance_id
          AND p.memory_id=NEW.target_memory_id AND NEW.target_version<=p.requested_version
          AND v.event_id=NEW.target_revision_event_id
    ) OR source_not_withdrawn(NEW.user_id,NEW.instance_id,NEW.source_turn_id) THEN
        RAISE EXCEPTION 'candidate audit requires prepared withdrawn target lineage';
    END IF;
    IF NEW.origin='EXPLICIT_EXTRACTION' THEN
        IF NOT EXISTS (
            SELECT 1 FROM memory_extraction_candidates c
            WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
              AND c.candidate_id=NEW.candidate_id AND c.source_turn_id=NEW.source_turn_id
              AND c.source_event_id=NEW.source_event_id AND c.target_memory_id=NEW.target_memory_id
              AND c.target_version=NEW.target_version AND c.status=NEW.status
        ) THEN
            RAISE EXCEPTION 'candidate audit does not match frozen explicit decision';
        END IF;
    ELSIF NEW.origin='REVIEWED_MODEL' THEN
        IF NOT EXISTS (
            SELECT 1 FROM memory_model_candidates c
            WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
              AND c.candidate_id=NEW.candidate_id AND c.source_turn_id=NEW.source_turn_id
              AND c.source_event_id=NEW.source_event_id AND c.approved_memory_id=NEW.target_memory_id
              AND c.approved_version=NEW.target_version AND c.status=NEW.status
        ) THEN
            RAISE EXCEPTION 'candidate audit does not match frozen model decision';
        END IF;
    ELSE
        RAISE EXCEPTION 'unknown candidate audit origin';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER exact_memory_candidate_audit BEFORE INSERT ON memory_candidate_audit
    FOR EACH ROW EXECUTE FUNCTION validate_memory_candidate_audit();

                AND jsonb_typeof(result_json->'version')='number'
                AND result_json->>'version' ~ '^[1-9][0-9]{0,18}
    ADD CONSTRAINT memory_receipts_retirement_activation_disabled CHECK(memory_replay_state='LIVE');

-- The original scoped uniqueness tuple remains reserved, including its
-- exact key. This is NOT a design for erasing a sensitive idempotency key.
-- A future separately reviewed migration must authorize the transition.
CREATE FUNCTION protect_retired_memory_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.memory_replay_state='RETIRED' THEN
            RAISE EXCEPTION 'retired Memory receipt requires an existing live receipt';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.memory_replay_state='RETIRED' THEN
        RAISE EXCEPTION 'retired Memory receipt is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        RETURN OLD;
    END IF;
    IF NEW.memory_replay_state='RETIRED' THEN
        IF (to_jsonb(NEW)-'memory_replay_state'-'request_fingerprint')
            IS DISTINCT FROM (to_jsonb(OLD)-'memory_replay_state'-'request_fingerprint')
            OR NOT EXISTS (
                SELECT 1 FROM memory_erasure_preparations p
                WHERE p.user_id=OLD.user_id AND p.instance_id=OLD.instance_id
                  AND p.memory_id::text=OLD.result_json->>'memory_id'
            ) THEN
            RAISE EXCEPTION 'retired Memory receipt requires unchanged prepared target and metadata';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_retired_memory_receipt
    BEFORE INSERT OR UPDATE OR DELETE ON command_receipts
    FOR EACH ROW EXECUTE FUNCTION protect_retired_memory_receipt();

-- Independent opaque decision mapping: deliberately no FK to the original
-- content-bearing candidate or to a semantic slot. Preparation is retained.
CREATE TABLE memory_candidate_audit (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    origin text NOT NULL CHECK(origin IN ('EXPLICIT_EXTRACTION','REVIEWED_MODEL')),
    candidate_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    source_event_id uuid NOT NULL,
    target_memory_id uuid NOT NULL,
    target_version bigint NOT NULL CHECK(target_version>=1),
    target_revision_event_id uuid NOT NULL,
    status text NOT NULL CHECK(
        (origin='EXPLICIT_EXTRACTION' AND status IN
            ('PENDING','ADMITTED','CORROBORATED','CONFLICT','STALE','APPROVED'))
        OR (origin='REVIEWED_MODEL' AND status='APPROVED')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(origin,candidate_id),
    FOREIGN KEY(user_id,instance_id,target_memory_id)
        REFERENCES memory_erasure_preparations(user_id,instance_id,memory_id),
    FOREIGN KEY(source_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(target_revision_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    CONSTRAINT memory_candidate_audit_activation_disabled CHECK(false)
);
CREATE INDEX memory_candidate_audit_scope_idx
    ON memory_candidate_audit(user_id,instance_id,target_memory_id,origin,candidate_id);
CREATE TRIGGER immutable_memory_candidate_audit BEFORE UPDATE OR DELETE
    ON memory_candidate_audit FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- Future archive admission must exactly match a frozen live decision and
-- revision lineage. No caller-supplied claim, slot or free-form metadata.
CREATE FUNCTION validate_memory_candidate_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM memory_erasure_preparations p
        JOIN memory_revisions v ON v.user_id=p.user_id AND v.instance_id=p.instance_id
            AND v.memory_id=p.memory_id AND v.version=NEW.target_version
        WHERE p.user_id=NEW.user_id AND p.instance_id=NEW.instance_id
          AND p.memory_id=NEW.target_memory_id AND NEW.target_version<=p.requested_version
          AND v.event_id=NEW.target_revision_event_id
    ) OR source_not_withdrawn(NEW.user_id,NEW.instance_id,NEW.source_turn_id) THEN
        RAISE EXCEPTION 'candidate audit requires prepared withdrawn target lineage';
    END IF;
    IF NEW.origin='EXPLICIT_EXTRACTION' THEN
        IF NOT EXISTS (
            SELECT 1 FROM memory_extraction_candidates c
            WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
              AND c.candidate_id=NEW.candidate_id AND c.source_turn_id=NEW.source_turn_id
              AND c.source_event_id=NEW.source_event_id AND c.target_memory_id=NEW.target_memory_id
              AND c.target_version=NEW.target_version AND c.status=NEW.status
        ) THEN
            RAISE EXCEPTION 'candidate audit does not match frozen explicit decision';
        END IF;
    ELSIF NEW.origin='REVIEWED_MODEL' THEN
        IF NOT EXISTS (
            SELECT 1 FROM memory_model_candidates c
            WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
              AND c.candidate_id=NEW.candidate_id AND c.source_turn_id=NEW.source_turn_id
              AND c.source_event_id=NEW.source_event_id AND c.approved_memory_id=NEW.target_memory_id
              AND c.approved_version=NEW.target_version AND c.status=NEW.status
        ) THEN
            RAISE EXCEPTION 'candidate audit does not match frozen model decision';
        END IF;
    ELSE
        RAISE EXCEPTION 'unknown candidate audit origin';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER exact_memory_candidate_audit BEFORE INSERT ON memory_candidate_audit
    FOR EACH ROW EXECUTE FUNCTION validate_memory_candidate_audit();

                AND result_json->'replayed'='false'::jsonb
                AND ((event_id IS NULL AND result_json->'event_id'='null'::jsonb
                      AND result_json->'unchanged'='true'::jsonb)
                     OR (event_id IS NOT NULL AND result_json->'event_id'=to_jsonb(event_id)
                         AND result_json->'unchanged'='false'::jsonb))) IS TRUE)),
    ADD CONSTRAINT memory_receipts_retirement_activation_disabled CHECK(memory_replay_state='LIVE');

-- The original scoped uniqueness tuple remains reserved, including its
-- exact key. This is NOT a design for erasing a sensitive idempotency key.
-- A future separately reviewed migration must authorize the transition.
CREATE FUNCTION protect_retired_memory_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.memory_replay_state='RETIRED' THEN
            RAISE EXCEPTION 'retired Memory receipt requires an existing live receipt';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.memory_replay_state='RETIRED' THEN
        RAISE EXCEPTION 'retired Memory receipt is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        RETURN OLD;
    END IF;
    IF NEW.memory_replay_state='RETIRED' THEN
        IF (to_jsonb(NEW)-'memory_replay_state'-'request_fingerprint')
            IS DISTINCT FROM (to_jsonb(OLD)-'memory_replay_state'-'request_fingerprint')
            OR NOT EXISTS (
                SELECT 1 FROM memory_erasure_preparations p
                WHERE p.user_id=OLD.user_id AND p.instance_id=OLD.instance_id
                  AND p.memory_id::text=OLD.result_json->>'memory_id'
            ) THEN
            RAISE EXCEPTION 'retired Memory receipt requires unchanged prepared target and metadata';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_retired_memory_receipt
    BEFORE INSERT OR UPDATE OR DELETE ON command_receipts
    FOR EACH ROW EXECUTE FUNCTION protect_retired_memory_receipt();

-- Independent opaque decision mapping: deliberately no FK to the original
-- content-bearing candidate or to a semantic slot. Preparation is retained.
CREATE TABLE memory_candidate_audit (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    origin text NOT NULL CHECK(origin IN ('EXPLICIT_EXTRACTION','REVIEWED_MODEL')),
    candidate_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    source_event_id uuid NOT NULL,
    target_memory_id uuid NOT NULL,
    target_version bigint NOT NULL CHECK(target_version>=1),
    target_revision_event_id uuid NOT NULL,
    status text NOT NULL CHECK(
        (origin='EXPLICIT_EXTRACTION' AND status IN
            ('PENDING','ADMITTED','CORROBORATED','CONFLICT','STALE','APPROVED'))
        OR (origin='REVIEWED_MODEL' AND status='APPROVED')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(origin,candidate_id),
    FOREIGN KEY(user_id,instance_id,target_memory_id)
        REFERENCES memory_erasure_preparations(user_id,instance_id,memory_id),
    FOREIGN KEY(source_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(target_revision_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    CONSTRAINT memory_candidate_audit_activation_disabled CHECK(false)
);
CREATE INDEX memory_candidate_audit_scope_idx
    ON memory_candidate_audit(user_id,instance_id,target_memory_id,origin,candidate_id);
CREATE TRIGGER immutable_memory_candidate_audit BEFORE UPDATE OR DELETE
    ON memory_candidate_audit FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- Future archive admission must exactly match a frozen live decision and
-- revision lineage. No caller-supplied claim, slot or free-form metadata.
CREATE FUNCTION validate_memory_candidate_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM memory_erasure_preparations p
        JOIN memory_revisions v ON v.user_id=p.user_id AND v.instance_id=p.instance_id
            AND v.memory_id=p.memory_id AND v.version=NEW.target_version
        WHERE p.user_id=NEW.user_id AND p.instance_id=NEW.instance_id
          AND p.memory_id=NEW.target_memory_id AND NEW.target_version<=p.requested_version
          AND v.event_id=NEW.target_revision_event_id
    ) OR source_not_withdrawn(NEW.user_id,NEW.instance_id,NEW.source_turn_id) THEN
        RAISE EXCEPTION 'candidate audit requires prepared withdrawn target lineage';
    END IF;
    IF NEW.origin='EXPLICIT_EXTRACTION' THEN
        IF NOT EXISTS (
            SELECT 1 FROM memory_extraction_candidates c
            WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
              AND c.candidate_id=NEW.candidate_id AND c.source_turn_id=NEW.source_turn_id
              AND c.source_event_id=NEW.source_event_id AND c.target_memory_id=NEW.target_memory_id
              AND c.target_version=NEW.target_version AND c.status=NEW.status
        ) THEN
            RAISE EXCEPTION 'candidate audit does not match frozen explicit decision';
        END IF;
    ELSIF NEW.origin='REVIEWED_MODEL' THEN
        IF NOT EXISTS (
            SELECT 1 FROM memory_model_candidates c
            WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
              AND c.candidate_id=NEW.candidate_id AND c.source_turn_id=NEW.source_turn_id
              AND c.source_event_id=NEW.source_event_id AND c.approved_memory_id=NEW.target_memory_id
              AND c.approved_version=NEW.target_version AND c.status=NEW.status
        ) THEN
            RAISE EXCEPTION 'candidate audit does not match frozen model decision';
        END IF;
    ELSE
        RAISE EXCEPTION 'unknown candidate audit origin';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER exact_memory_candidate_audit BEFORE INSERT ON memory_candidate_audit
    FOR EACH ROW EXECUTE FUNCTION validate_memory_candidate_audit();
