-- First enforceable, explicitly approved owner retention policy.
-- Applies ONLY to collected_diagnostics in the exact user/instance scope.
-- Legacy bounded telemetry expiry remains unchanged until revision 1.
ALTER TABLE diagnostic_collection_scopes
    ADD COLUMN retention_revision bigint NOT NULL DEFAULT 0 CHECK(retention_revision>=0),
    ADD COLUMN retention_max_age_seconds integer CHECK(retention_max_age_seconds BETWEEN 1 AND 900),
    ADD COLUMN erased_through timestamptz,
    ADD CONSTRAINT diagnostic_retention_head_shape CHECK(
        (retention_revision=0 AND retention_max_age_seconds IS NULL AND erased_through IS NULL)
        OR (retention_revision>0 AND retention_max_age_seconds IS NOT NULL));
CREATE TABLE diagnostic_retention_receipts (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    revision bigint NOT NULL CHECK(revision>=1),
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    action text NOT NULL CHECK(action IN ('APPROVE_DIAGNOSTIC_RETENTION','ERASE_COLLECTED_DIAGNOSTICS')),
    policy_ref uuid NOT NULL,
    inventory_ref uuid NOT NULL,
    authorization_ref uuid NOT NULL,
    max_age_seconds integer NOT NULL CHECK(max_age_seconds BETWEEN 1 AND 900),
    erased_through timestamptz,
    shortened_count integer NOT NULL CHECK(shortened_count BETWEEN 0 AND 1024),
    deleted_count integer NOT NULL CHECK(deleted_count BETWEEN 0 AND 1024),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,revision),
    UNIQUE(user_id,instance_id,request_id),
    CHECK((action='APPROVE_DIAGNOSTIC_RETENTION' AND deleted_count=0)
       OR (action='ERASE_COLLECTED_DIAGNOSTICS' AND shortened_count=0 AND erased_through IS NOT NULL)),
    FOREIGN KEY(user_id,instance_id) REFERENCES diagnostic_collection_scopes(user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_diagnostic_retention_receipts BEFORE UPDATE OR DELETE
    ON diagnostic_retention_receipts FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- The collector already locks this scope row exclusively. The database fence
-- also covers old collector binaries and delayed/replayed insert batches.
CREATE FUNCTION fence_collected_diagnostic_retention() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    head diagnostic_collection_scopes%ROWTYPE;
BEGIN
    SELECT * INTO head FROM diagnostic_collection_scopes
        WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id FOR SHARE;
    IF NOT FOUND OR head.retention_revision=0 THEN
        RETURN NEW;
    END IF;
    IF head.erased_through IS NOT NULL AND NEW.recorded_at<=head.erased_through THEN
        RETURN NULL;
    END IF;
    NEW.expires_at:=least(NEW.expires_at,
        NEW.recorded_at+make_interval(secs=>head.retention_max_age_seconds));
    IF NEW.expires_at<=clock_timestamp() THEN
        RETURN NULL;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER fence_collected_diagnostic_retention_insert BEFORE INSERT ON collected_diagnostics
    FOR EACH ROW EXECUTE FUNCTION fence_collected_diagnostic_retention();


-- The owner head cannot be reset, extended, or advanced without its matching
-- immutable receipt. Ordinary collector last_sequence updates are unchanged.
CREATE FUNCTION protect_diagnostic_retention_head() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.retention_revision<>0 THEN
            RAISE EXCEPTION 'new diagnostic scope must start at legacy revision zero';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.retention_revision,NEW.retention_max_age_seconds,NEW.erased_through)
       IS NOT DISTINCT FROM
       (OLD.retention_revision,OLD.retention_max_age_seconds,OLD.erased_through) THEN
        RETURN NEW;
    END IF;
    IF NEW.retention_revision<>OLD.retention_revision+1
        OR (OLD.retention_max_age_seconds IS NOT NULL AND
            (NEW.retention_max_age_seconds IS NULL OR NEW.retention_max_age_seconds>OLD.retention_max_age_seconds))
        OR (OLD.erased_through IS NOT NULL AND
            (NEW.erased_through IS NULL OR NEW.erased_through<OLD.erased_through)) THEN
        RAISE EXCEPTION 'diagnostic retention head cannot regress or skip revisions';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_diagnostic_retention_head BEFORE INSERT OR UPDATE ON diagnostic_collection_scopes
    FOR EACH ROW EXECUTE FUNCTION protect_diagnostic_retention_head();

CREATE FUNCTION check_diagnostic_retention_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM diagnostic_retention_receipts r
                  WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id
                  AND r.revision=NEW.retention_revision
                  AND r.max_age_seconds=NEW.retention_max_age_seconds
                  AND r.erased_through IS NOT DISTINCT FROM NEW.erased_through) THEN
        RAISE EXCEPTION 'diagnostic retention head requires exact durable receipt';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER check_diagnostic_retention_receipt AFTER UPDATE ON diagnostic_collection_scopes
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (OLD.retention_revision IS DISTINCT FROM NEW.retention_revision)
    EXECUTE FUNCTION check_diagnostic_retention_receipt();
