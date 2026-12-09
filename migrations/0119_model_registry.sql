-- F3a: per-user shared policy with instance narrowing. Each revision is
-- immutable through the owner API; no raw credential, prompt or usage.
CREATE TABLE model_registry_revisions (
    user_id uuid NOT NULL REFERENCES users(id),
    revision bigint NOT NULL CHECK (revision>=1),
    audit_instance_id uuid NOT NULL,
    request_id uuid NOT NULL,
    request_sha256 char(64) NOT NULL,
    spec jsonb NOT NULL CHECK (jsonb_typeof(spec)='object' AND octet_length(spec::text)<=262144),
    event_id uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (user_id,revision),
    UNIQUE (user_id,request_id),
    FOREIGN KEY (user_id,audit_instance_id) REFERENCES persona_instances(user_id,id),
    FOREIGN KEY (event_id,user_id,audit_instance_id) REFERENCES events(event_id,user_id,instance_id)
);
