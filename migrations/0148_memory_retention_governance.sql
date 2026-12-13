-- F7c3d12: scoped operator-attested policy and hold ledger. No destructive
-- authorization is consumed and none of the eight activation CHECKs change.
CREATE TABLE memory_retention_governance_scopes (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    PRIMARY KEY(user_id,instance_id),
    FOREIGN KEY(user_id,instance_id) REFERENCES persona_instances(user_id,id)
);
CREATE TRIGGER immutable_retention_governance_scope BEFORE UPDATE OR DELETE
    ON memory_retention_governance_scopes FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

CREATE TABLE memory_retention_governance_revisions (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    revision bigint NOT NULL CHECK(revision>=1),
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    action text NOT NULL CHECK(action IN ('SET_POLICY','PLACE_HOLD','RELEASE_HOLD','INVALIDATE_OWNER_APPROVALS')),
    hold_id uuid,
    memory_id uuid,
    command_json jsonb NOT NULL,
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,revision),
    UNIQUE(user_id,instance_id,request_id),
    FOREIGN KEY(user_id,instance_id) REFERENCES memory_retention_governance_scopes(user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id),
    CHECK ((action IN ('PLACE_HOLD','RELEASE_HOLD') AND hold_id IS NOT NULL)
        OR (action IN ('SET_POLICY','INVALIDATE_OWNER_APPROVALS') AND hold_id IS NULL AND memory_id IS NULL)),
    CHECK ((jsonb_typeof(command_json)='object' AND command_json->>'action'=action
        AND command_json->>'request_id'=request_id::text
        AND command_json->>'expected_revision'=(revision-1)::text) IS TRUE)
);
CREATE INDEX retention_governance_policy_idx ON memory_retention_governance_revisions
    (user_id,instance_id,revision DESC) WHERE action='SET_POLICY';
CREATE INDEX retention_governance_hold_idx ON memory_retention_governance_revisions
    (user_id,instance_id,hold_id,revision DESC) WHERE hold_id IS NOT NULL;
CREATE TRIGGER immutable_retention_governance_revision BEFORE UPDATE OR DELETE
    ON memory_retention_governance_revisions FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- Exact object authorization is a recorded review, not a capability or
-- execution receipt. Only the trusted local owner adapter writes this table.
CREATE TABLE memory_owner_disposition_authorizations (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    memory_id uuid NOT NULL,
    governance_revision bigint NOT NULL CHECK(governance_revision>=1),
    policy_revision bigint NOT NULL CHECK(policy_revision BETWEEN 1 AND governance_revision),
    kind text NOT NULL CHECK(kind IN ('DIRECT_MEMORY_REMOVE','CANDIDATE_ARCHIVE',
        'RECEIPT_RETIRE','EVENT_RETIRE','EVENT_CLEAR_PAYLOAD','DELIVERY_RETIRE','OUTBOX_RETIRE')),
    object_id uuid NOT NULL,
    command_json jsonb NOT NULL,
    manifest_sha256 text NOT NULL CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
    object_sha256 text NOT NULL CHECK(object_sha256 ~ '^[0-9a-f]{64}$'),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    expires_at timestamptz NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,request_id),
    FOREIGN KEY(user_id,instance_id,governance_revision)
        REFERENCES memory_retention_governance_revisions(user_id,instance_id,revision),
    FOREIGN KEY(user_id,instance_id,policy_revision)
        REFERENCES memory_retention_governance_revisions(user_id,instance_id,revision),
    FOREIGN KEY(user_id,instance_id,memory_id)
        REFERENCES memory_erasure_preparations(user_id,instance_id,memory_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id),
    CHECK(expires_at>recorded_at),
    CHECK ((jsonb_typeof(command_json)='object' AND command_json->>'request_id'=request_id::text
        AND command_json->>'kind'=kind AND command_json->>'object_id'=object_id::text
        AND command_json->>'expected_governance_revision'=governance_revision::text
        AND command_json->'target'->>'memory_id'=memory_id::text) IS TRUE)
);
CREATE INDEX memory_disposition_target_idx ON memory_owner_disposition_authorizations
    (user_id,instance_id,memory_id,kind,object_id);
CREATE TRIGGER immutable_memory_owner_disposition BEFORE UPDATE OR DELETE
    ON memory_owner_disposition_authorizations FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();
