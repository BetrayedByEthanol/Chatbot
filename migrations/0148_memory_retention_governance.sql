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

-- Serialize even a direct insert against the same scope lock. This is a
-- database consistency fence, not authentication of the operator or policy.
CREATE FUNCTION fence_retention_governance_append() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    latest bigint;
    prior_action text;
    prior_memory uuid;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'retention governance append requires read committed';
    END IF;
    PERFORM 1 FROM memory_retention_governance_scopes s
        WHERE s.user_id=NEW.user_id AND s.instance_id=NEW.instance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'retention governance scope unavailable';
    END IF;
    SELECT coalesce(max(revision),0) INTO latest FROM memory_retention_governance_revisions
        WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id;
    IF NEW.revision<>latest+1 THEN
        RAISE EXCEPTION 'retention governance revision changed';
    END IF;
    IF EXISTS(SELECT 1 FROM memory_owner_disposition_authorizations a
              WHERE a.user_id=NEW.user_id AND a.instance_id=NEW.instance_id AND a.request_id=NEW.request_id) THEN
        RAISE EXCEPTION 'retention governance request already reserved';
    END IF;
    IF NEW.hold_id IS NOT NULL THEN
        IF NEW.command_json->>'hold_id' IS DISTINCT FROM NEW.hold_id::text
           OR NEW.command_json->>'memory_id' IS DISTINCT FROM NEW.memory_id::text
           OR (NEW.memory_id IS NOT NULL AND NOT EXISTS(
                SELECT 1 FROM memory_records m WHERE m.user_id=NEW.user_id
                  AND m.instance_id=NEW.instance_id AND m.memory_id=NEW.memory_id)) THEN
            RAISE EXCEPTION 'retention hold identity unavailable';
        END IF;
        SELECT action,memory_id INTO prior_action,prior_memory
            FROM memory_retention_governance_revisions
            WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id AND hold_id=NEW.hold_id
            ORDER BY revision DESC LIMIT 1;
        IF (NEW.action='PLACE_HOLD' AND prior_action IS NOT NULL)
            OR (NEW.action='RELEASE_HOLD' AND
                 (prior_action IS DISTINCT FROM 'PLACE_HOLD' OR prior_memory IS DISTINCT FROM NEW.memory_id)) THEN
            RAISE EXCEPTION 'retention hold transition denied';
        END IF;
    END IF;
    NEW.recorded_at=clock_timestamp();
    IF NEW.action='SET_POLICY' AND
        ((NEW.command_json->>'valid_until')::timestamptz>NEW.recorded_at) IS NOT TRUE THEN
        RAISE EXCEPTION 'retention policy expiry invalid';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER exact_retention_governance_append BEFORE INSERT ON memory_retention_governance_revisions
    FOR EACH ROW EXECUTE FUNCTION fence_retention_governance_append();

CREATE FUNCTION fence_owner_disposition_append() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    latest bigint;
    latest_policy bigint;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'owner review append requires read committed';
    END IF;
    PERFORM 1 FROM memory_retention_governance_scopes s
        WHERE s.user_id=NEW.user_id AND s.instance_id=NEW.instance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'retention governance scope unavailable';
    END IF;
    SELECT max(revision),max(revision) FILTER (WHERE action='SET_POLICY')
        INTO latest,latest_policy FROM memory_retention_governance_revisions
        WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id;
    IF latest IS DISTINCT FROM NEW.governance_revision
        OR latest_policy IS DISTINCT FROM NEW.policy_revision
        OR EXISTS(SELECT 1 FROM memory_retention_governance_revisions g
             WHERE g.user_id=NEW.user_id AND g.instance_id=NEW.instance_id AND g.request_id=NEW.request_id)
        OR EXISTS(SELECT 1 FROM (
            SELECT DISTINCT ON (hold_id) action,memory_id
            FROM memory_retention_governance_revisions
            WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id AND hold_id IS NOT NULL
            ORDER BY hold_id,revision DESC
        ) h WHERE h.action='PLACE_HOLD' AND (h.memory_id IS NULL OR h.memory_id=NEW.memory_id))
        OR EXISTS(SELECT 1 FROM memory_retention_governance_revisions h
             WHERE h.user_id=NEW.user_id AND h.instance_id=NEW.instance_id
               AND h.hold_id IS NOT NULL AND h.revision>NEW.policy_revision
               AND (h.memory_id IS NULL OR h.memory_id=NEW.memory_id))
        OR NOT EXISTS(SELECT 1 FROM memory_erasure_preparations p
             JOIN memory_erasure_requests e ON e.user_id=p.user_id AND e.instance_id=p.instance_id
               AND e.memory_id=p.memory_id AND e.request_id=p.erasure_request_id
               AND e.requested_version=p.requested_version
             JOIN historical_recall_revisions h ON h.user_id=p.user_id AND h.instance_id=p.instance_id
             JOIN memory_retention_governance_revisions g
               ON g.user_id=p.user_id AND g.instance_id=p.instance_id AND g.revision=NEW.policy_revision
             WHERE p.user_id=NEW.user_id AND p.instance_id=NEW.instance_id AND p.memory_id=NEW.memory_id
               AND e.status='PENDING_RETENTION_REVIEW'
               AND p.manifest_sha256=NEW.manifest_sha256
               AND p.request_id::text=NEW.command_json->'target'->>'preparation_request_id'
               AND p.erasure_request_id::text=NEW.command_json->'target'->>'erasure_request_id'
               AND p.requested_version::text=NEW.command_json->'target'->>'requested_version'
               AND p.review_revision::text=NEW.command_json->'target'->>'expected_review_revision'
               AND p.review_revision=(SELECT max(r.review_revision) FROM memory_retention_reviews r
                   WHERE r.user_id=p.user_id AND r.instance_id=p.instance_id AND r.memory_id=p.memory_id)
               AND h.revision::text=NEW.command_json->'target'->>'expected_historical_revision'
               AND h.revision>=p.fence_revision
               AND p.policy_ref::text=g.command_json->>'policy_ref'
               AND g.command_json->>'mode'='ALLOW_EXACT_OWNER_REVIEW'
               AND g.command_json->'hold_inventory_reviewed'='true'::jsonb
               AND (g.command_json->'residual_metadata') @> '{
                   "idempotency_keys":"RETAIN_REVIEWED","source_event_keys":"RETAIN_REVIEWED",
                   "source_labels":"RETAIN_REVIEWED","delivery_diagnostics":"RETAIN_REVIEWED",
                   "consumer_identifiers":"RETAIN_REVIEWED","opaque_identity_reservations":"RETAIN_REVIEWED",
                   "request_fingerprints":"CLEAR_ON_REVIEWED_RETIREMENT"}'::jsonb
               AND extract(epoch FROM clock_timestamp()-e.recorded_at)>=
                   (g.command_json->>'minimum_request_age_seconds')::integer
               AND NEW.expires_at<=(g.command_json->>'valid_until')::timestamptz)
    THEN
        RAISE EXCEPTION 'owner review governance boundary changed';
    END IF;
    NEW.recorded_at=clock_timestamp();
    IF NEW.expires_at<=NEW.recorded_at THEN
        RAISE EXCEPTION 'owner review expired';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER exact_memory_owner_disposition_append BEFORE INSERT ON memory_owner_disposition_authorizations
    FOR EACH ROW EXECUTE FUNCTION fence_owner_disposition_append();
