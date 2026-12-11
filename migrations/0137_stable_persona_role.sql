-- F7c2b: shared definition owner revisions; revision zero is the implicit
-- legacy assistant contract. No per-user role override or permission grant.
ALTER TABLE persona_definitions ADD COLUMN role_revision bigint NOT NULL DEFAULT 0
    CHECK(role_revision>=0);
ALTER TABLE persona_instances ADD UNIQUE(user_id,id,persona_id);

CREATE TABLE persona_role_revisions (
    persona_id uuid NOT NULL REFERENCES persona_definitions(id),
    revision bigint NOT NULL CHECK(revision>=1),
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    audit_user_id uuid NOT NULL,
    audit_instance_id uuid NOT NULL,
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    spec jsonb NOT NULL CHECK(jsonb_typeof(spec)='object'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(persona_id,revision),
    UNIQUE(persona_id,request_id),
    FOREIGN KEY(audit_user_id,audit_instance_id,persona_id)
        REFERENCES persona_instances(user_id,id,persona_id),
    FOREIGN KEY(event_id,audit_user_id,audit_instance_id)
        REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_persona_role_revisions BEFORE UPDATE OR DELETE
    ON persona_role_revisions FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

-- Protect the stable identity and prevent pointer rollback/skipping.
CREATE FUNCTION check_persona_role_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.stable_key IS DISTINCT FROM OLD.stable_key THEN
        RAISE EXCEPTION 'stable persona identity cannot change';
    END IF;
    IF NEW.role_revision IS DISTINCT FROM OLD.role_revision AND
       (NEW.role_revision <> OLD.role_revision+1 OR NOT EXISTS(
           SELECT 1 FROM persona_role_revisions r
           WHERE r.persona_id=NEW.id AND r.revision=NEW.role_revision)) THEN
        RAISE EXCEPTION 'invalid persona role revision transition';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER persona_role_revision_transition BEFORE UPDATE ON persona_definitions
    FOR EACH ROW EXECUTE FUNCTION check_persona_role_revision();

ALTER TABLE conversation_responses ADD COLUMN role_revision bigint NOT NULL DEFAULT 0
    CHECK(role_revision>=0);
ALTER TABLE background_preparation_epochs ADD COLUMN role_revision bigint NOT NULL DEFAULT 0
    CHECK(role_revision>=0);
