-- F5a: exact trusted local configuration approval and owner-linked receipt.
-- No inspection bearer is upgraded, no conversational evidence manufactured.
CREATE TABLE admin_configuration_receipts (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('REPLACE_REGISTRY','REPLACE_BUDGETS')),
    approval_sha256 char(64) NOT NULL CHECK (approval_sha256 ~ '^[0-9a-f]{64}$'),
    owner_revision bigint NOT NULL CHECK (owner_revision>=1),
    owner_event_id uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (user_id,request_id),
    UNIQUE (owner_event_id),
    FOREIGN KEY (user_id,instance_id) REFERENCES persona_instances(user_id,id),
    FOREIGN KEY (owner_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id)
);
