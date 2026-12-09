-- P3.5-F1: local, explicitly provisioned inspection credentials.
-- No lifecycle authority or application session inheritance.
CREATE TABLE inspection_sessions (
    session_id uuid PRIMARY KEY,
    principal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('USER','OBSERVER','ADMINISTRATOR','DEVELOPER')),
    token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
    private_read boolean NOT NULL DEFAULT false,
    private_export boolean NOT NULL DEFAULT false,
    sensitive_grant_ref uuid,
    issued_by_sha256 text NOT NULL CHECK (issued_by_sha256 ~ '^[0-9a-f]{64}$'),
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoked_by_sha256 text CHECK (revoked_by_sha256 ~ '^[0-9a-f]{64}$'),
    FOREIGN KEY (user_id, instance_id) REFERENCES persona_instances(user_id,id),
    CHECK (expires_at > issued_at AND expires_at <= issued_at + interval '24 hours'),
    CHECK (NOT private_export OR private_read),
    CHECK ((private_read AND sensitive_grant_ref IS NOT NULL
            AND expires_at <= issued_at + interval '15 minutes')
           OR (NOT private_read AND sensitive_grant_ref IS NULL)),
    CHECK ((revoked_at IS NULL) = (revoked_by_sha256 IS NULL))
);
CREATE INDEX inspection_sessions_scope_idx ON inspection_sessions(user_id,instance_id);
-- Decision/access audit is distinct from domain events, receipts and outbox.
-- No request body, bearer, arbitrary reason, raw source_id or unverified target.
CREATE TABLE inspection_audit (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES inspection_sessions(session_id) ON DELETE CASCADE,
    action text NOT NULL CHECK (action IN
        ('ISSUE','REVOKE','READ_METADATA','READ_PRIVATE','EXPORT_PRIVATE','ADMIN_MUTATION')),
    outcome text NOT NULL CHECK (outcome IN ('ALLOWED','DENIED')),
    reason text NOT NULL CHECK (reason IN
        ('ISSUED','REVOKED','GRANTED','SCOPE_MISMATCH','EXPIRED','SESSION_REVOKED',
         'PERMISSION_REQUIRED','TARGET_UNAVAILABLE')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX inspection_audit_session_time_idx ON inspection_audit(session_id,recorded_at,audit_id);
-- Unknown/malformed credentials cannot supply an audit identity or target.
-- A constant-size aggregate records denials without storing attacker input.
CREATE TABLE inspection_unknown_denials (
    singleton boolean PRIMARY KEY CHECK (singleton),
    attempts bigint NOT NULL CHECK (attempts > 0),
    last_seen_at timestamptz NOT NULL
);
