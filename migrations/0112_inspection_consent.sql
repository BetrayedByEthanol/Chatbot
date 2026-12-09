-- P3.5-F1b: sensitive access requires explicit, current, local user consent.
-- Prior F1 opaque refs were not proof of consent. Fail closed: preserve
-- metadata access and historical audit, remove only unverified privileges.
CREATE TABLE inspection_consents (
    grant_id uuid PRIMARY KEY,
    request_id uuid NOT NULL,
    application_session_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    selection_generation bigint NOT NULL CHECK (selection_generation>=1),
    principal_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('USER','OBSERVER','ADMINISTRATOR','DEVELOPER')),
    requested_ttl_seconds integer NOT NULL CHECK (requested_ttl_seconds BETWEEN 1 AND 900),
    private_export boolean NOT NULL,
    private_capture boolean NOT NULL,
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoked_by_kind text CHECK (revoked_by_kind IN ('USER','OPERATOR')),
    UNIQUE(application_session_id,request_id),
    UNIQUE(grant_id,user_id,instance_id,principal_id,role),
    FOREIGN KEY(application_session_id,user_id,instance_id,conversation_id,selection_generation)
      REFERENCES application_sessions(session_id,user_id,instance_id,conversation_id,selection_generation),
    CHECK(expires_at>issued_at AND expires_at<=issued_at+interval '15 minutes'),
    CHECK((revoked_at IS NULL)=(revoked_by_kind IS NULL))
);
CREATE INDEX inspection_consents_scope_idx ON inspection_consents(user_id,instance_id,expires_at);
UPDATE inspection_sessions SET private_read=false,private_export=false,sensitive_grant_ref=NULL
 WHERE private_read;
ALTER TABLE inspection_sessions ADD COLUMN private_capture boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT inspection_capture_requires_read CHECK (NOT private_capture OR private_read),
    ADD CONSTRAINT inspection_consent_scope_fk
      FOREIGN KEY(sensitive_grant_ref,user_id,instance_id,principal_id,role)
      REFERENCES inspection_consents(grant_id,user_id,instance_id,principal_id,role);
CREATE INDEX inspection_sessions_grant_idx ON inspection_sessions(sensitive_grant_ref)
 WHERE sensitive_grant_ref IS NOT NULL;
CREATE INDEX inspection_sessions_expiry_idx ON inspection_sessions(user_id,expires_at);
ALTER TABLE inspection_audit DROP CONSTRAINT inspection_audit_action_check,
    ADD CONSTRAINT inspection_audit_action_check CHECK(action IN
      ('ISSUE','REVOKE','READ_METADATA','READ_PRIVATE','EXPORT_PRIVATE','CAPTURE_PRIVATE','ADMIN_MUTATION'));
-- Cleanup must never cascade away a fresh access audit.
ALTER TABLE inspection_audit DROP CONSTRAINT inspection_audit_session_id_fkey,
    ADD CONSTRAINT inspection_audit_session_id_fkey FOREIGN KEY(session_id)
      REFERENCES inspection_sessions(session_id);
CREATE INDEX inspection_audit_retention_idx ON inspection_audit(recorded_at,audit_id);
