-- F4b: immutable budget policy and one reservation per existing dispatch.
-- No activation of live routing enforcement or backfill of unknown usage.
CREATE TABLE execution_budget_revisions (
    user_id uuid NOT NULL REFERENCES users(id),
    revision bigint NOT NULL CHECK (revision >= 1),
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

CREATE TABLE model_budget_reservations (
    dispatch_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    budget_revision bigint NOT NULL CHECK (budget_revision >= 1),
    input_tokens_reserved integer NOT NULL CHECK (input_tokens_reserved > 0),
    output_tokens_reserved integer NOT NULL CHECK (output_tokens_reserved > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (user_id,instance_id,dispatch_id)
        REFERENCES model_dispatches(user_id,instance_id,dispatch_id),
    FOREIGN KEY (user_id,budget_revision)
        REFERENCES execution_budget_revisions(user_id,revision)
);
CREATE INDEX model_dispatch_budget_window_idx ON model_dispatches(user_id,created_at)
    WHERE status<>'REJECTED';
