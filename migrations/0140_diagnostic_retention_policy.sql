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
