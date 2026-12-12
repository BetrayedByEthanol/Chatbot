-- Durable preparation only. Neither this marker nor its digest authorizes
-- destruction. Keep the existing identity/slot and exact pending request.
CREATE TABLE memory_erasure_preparations (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    memory_id uuid NOT NULL,
    erasure_request_id uuid NOT NULL,
    requested_version bigint NOT NULL CHECK(requested_version>=1),
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    review_revision bigint NOT NULL CHECK(review_revision>=1),
    historical_revision bigint NOT NULL CHECK(historical_revision>=0),
    fence_revision bigint NOT NULL CHECK(fence_revision=historical_revision+1),
    policy_ref uuid NOT NULL,
    inventory_ref uuid NOT NULL,
    authorization_ref uuid NOT NULL,
    manifest_version integer NOT NULL CHECK(manifest_version=1),
    manifest_sha256 text NOT NULL CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    owner_counts jsonb NOT NULL CHECK(jsonb_typeof(owner_counts)='object'),
    source_count integer NOT NULL CHECK(source_count BETWEEN 1 AND 128),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,memory_id),
    UNIQUE(user_id,instance_id,request_id),
    FOREIGN KEY(user_id,instance_id,memory_id,erasure_request_id,requested_version)
        REFERENCES memory_erasure_requests(user_id,instance_id,memory_id,request_id,requested_version),
    FOREIGN KEY(user_id,instance_id,memory_id,review_revision)
        REFERENCES memory_retention_reviews(user_id,instance_id,memory_id,review_revision),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_memory_erasure_preparation BEFORE UPDATE OR DELETE
    ON memory_erasure_preparations FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- Exact identity reservation: the original request and FK keep the existing
-- Memory ID and unique slot occupied. No permanent slot hash is introduced.
-- Freeze only direct linked rows; same-slot but unlinked candidates are not
-- attributed to this identity. Separate OLD and NEW checks cover relinking.
CREATE FUNCTION require_unprepared_memory_copy(uid uuid,iid uuid,mid uuid)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF mid IS NULL THEN
        RETURN;
    END IF;
    -- Serialize at the late owner boundary. Existing exclusive revision
    -- writers already hold this lock. Do not upgrade SHARE to UPDATE.
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=uid AND instance_id=iid FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Memory copy scope unavailable';
    END IF;
    IF EXISTS(SELECT 1 FROM memory_erasure_preparations p
              WHERE p.user_id=uid AND p.instance_id=iid AND p.memory_id=mid) THEN
        RAISE EXCEPTION 'prepared Memory copy is frozen pending erasure review';
    END IF;
END $$;

CREATE FUNCTION fence_prepared_memory_copy() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    old_mid uuid;
    new_mid uuid;
    link_key text:=TG_ARGV[0];
BEGIN
    IF TG_OP='UPDATE' AND NEW IS NOT DISTINCT FROM OLD THEN
        RETURN NULL;
    END IF;
    IF TG_OP<>'INSERT' THEN
        old_mid:=(to_jsonb(OLD)->>link_key)::uuid;
        PERFORM require_unprepared_memory_copy(OLD.user_id,OLD.instance_id,old_mid);
    END IF;
    IF TG_OP<>'DELETE' THEN
        new_mid:=(to_jsonb(NEW)->>link_key)::uuid;
        IF TG_OP='INSERT' THEN
            PERFORM require_unprepared_memory_copy(NEW.user_id,NEW.instance_id,new_mid);
        ELSIF (NEW.user_id,NEW.instance_id,new_mid) IS DISTINCT FROM
              (OLD.user_id,OLD.instance_id,old_mid) THEN
            PERFORM require_unprepared_memory_copy(NEW.user_id,NEW.instance_id,new_mid);
        END IF;
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER prepared_copy_fence_memory_revisions
    AFTER INSERT OR UPDATE OR DELETE ON memory_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_prepared_memory_copy('memory_id');
CREATE CONSTRAINT TRIGGER prepared_copy_fence_memory_claim_support
    AFTER INSERT OR UPDATE OR DELETE ON memory_claim_support DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_prepared_memory_copy('memory_id');
CREATE CONSTRAINT TRIGGER prepared_copy_fence_memory_meaning_components
    AFTER INSERT OR UPDATE OR DELETE ON memory_meaning_components DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_prepared_memory_copy('memory_id');
CREATE CONSTRAINT TRIGGER prepared_copy_fence_memory_meaning_associations
    AFTER INSERT OR UPDATE OR DELETE ON memory_meaning_associations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_prepared_memory_copy('memory_id');
CREATE CONSTRAINT TRIGGER prepared_copy_fence_memory_extraction_candidates
    AFTER INSERT OR UPDATE OR DELETE ON memory_extraction_candidates DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_prepared_memory_copy('target_memory_id');
CREATE CONSTRAINT TRIGGER prepared_copy_fence_memory_model_candidates
    AFTER INSERT OR UPDATE OR DELETE ON memory_model_candidates DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_prepared_memory_copy('approved_memory_id');
CREATE CONSTRAINT TRIGGER prepared_copy_fence_memory_entity_evidence_links
    AFTER INSERT OR UPDATE OR DELETE ON memory_entity_evidence_links DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_prepared_memory_copy('memory_id');


-- The persisted marker and revision fence are inseparable. Fail closed if
-- an older/incorrect writer tries to create a marker without its new fence.
CREATE FUNCTION check_memory_erasure_preparation_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM historical_recall_revisions r
                  WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id
                    AND r.revision=NEW.fence_revision) THEN
        RAISE EXCEPTION 'Memory preparation requires its committed historical fence';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER memory_erasure_preparation_fence
    AFTER INSERT ON memory_erasure_preparations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION check_memory_erasure_preparation_fence();
