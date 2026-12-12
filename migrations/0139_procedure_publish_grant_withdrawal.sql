-- A publisher grant is user x shared definition, not an instance execution grant.
-- Pin a specific provisioned grant; preserve old grant/provenance on withdrawal.
ALTER TABLE procedure_publish_grants ADD COLUMN grant_id uuid NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE procedure_publish_grants ADD UNIQUE(user_id,persona_id,grant_id);
CREATE TABLE procedure_publish_grant_withdrawals (
    user_id uuid NOT NULL,
    persona_id uuid NOT NULL,
    grant_id uuid NOT NULL,
    audit_instance_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    request_id uuid NOT NULL,
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,persona_id,grant_id),
    UNIQUE(user_id,request_id),
    FOREIGN KEY(user_id,persona_id,grant_id) REFERENCES procedure_publish_grants(user_id,persona_id,grant_id),
    FOREIGN KEY(user_id,audit_instance_id,persona_id) REFERENCES persona_instances(user_id,id,persona_id),
    FOREIGN KEY(event_id,user_id,audit_instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_publish_grant_withdrawals BEFORE UPDATE OR DELETE
    ON procedure_publish_grant_withdrawals FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();
CREATE FUNCTION protect_procedure_publish_grant_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.user_id,NEW.persona_id,NEW.grant_id) IS DISTINCT FROM
       (OLD.user_id,OLD.persona_id,OLD.grant_id) THEN
        RAISE EXCEPTION 'publishing grant identity cannot change';
    END IF;
    IF EXISTS(SELECT 1 FROM procedure_publish_grant_withdrawals w
              WHERE w.user_id=OLD.user_id AND w.persona_id=OLD.persona_id AND w.grant_id=OLD.grant_id)
       AND (NEW.active OR NEW.granted_by IS DISTINCT FROM OLD.granted_by
            OR NEW.granted_at IS DISTINCT FROM OLD.granted_at) THEN
        RAISE EXCEPTION 'withdrawn publishing grant cannot be restored or rewritten';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_publish_grant_identity BEFORE UPDATE ON procedure_publish_grants
    FOR EACH ROW EXECUTE FUNCTION protect_procedure_publish_grant_identity();
