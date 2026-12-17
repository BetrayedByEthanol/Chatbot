-- Background recovery is a separately issued, permanently restricted bearer.
-- Historical ordinary sessions retain their exact prior permissions.
ALTER TABLE application_sessions
    ADD COLUMN lifecycle_only boolean NOT NULL DEFAULT false;

CREATE FUNCTION guard_application_session_purpose() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.lifecycle_only IS DISTINCT FROM OLD.lifecycle_only THEN
        RAISE EXCEPTION 'application session purpose is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_application_session_purpose
    BEFORE UPDATE OF lifecycle_only ON application_sessions
    FOR EACH ROW EXECUTE FUNCTION guard_application_session_purpose();
