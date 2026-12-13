-- F7c3d15: durable cross-owner review attestations, never execution grants.
-- All ten existing activation CHECKs and deferred commit denial remain.
CREATE TABLE memory_cross_owner_reviews (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    memory_id uuid NOT NULL,
    owner text NOT NULL CHECK(owner IN ('MEMORY','CONVERSATION','COGNITION','EMOTION','RELATIONSHIP',
        'GOAL','TASK','PROCEDURE','RUNTIME','EXTERNAL')),
    governance_revision bigint NOT NULL CHECK(governance_revision>=1),
    policy_revision bigint NOT NULL CHECK(policy_revision BETWEEN 1 AND governance_revision),
    manifest_sha256 text NOT NULL CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
    inventory_sha256 text NOT NULL CHECK(inventory_sha256 ~ '^[0-9a-f]{64}$'),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    decision_count integer NOT NULL CHECK(decision_count BETWEEN 0 AND 256),
    command_json jsonb NOT NULL,
    expires_at timestamptz NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,request_id),
    FOREIGN KEY(user_id,instance_id,memory_id)
        REFERENCES memory_erasure_preparations(user_id,instance_id,memory_id),
    FOREIGN KEY(user_id,instance_id,governance_revision)
        REFERENCES memory_retention_governance_revisions(user_id,instance_id,revision),
    FOREIGN KEY(user_id,instance_id,policy_revision)
        REFERENCES memory_retention_governance_revisions(user_id,instance_id,revision),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id),
    CHECK ((jsonb_typeof(command_json)='object' AND command_json->>'contract_version'='1'
        AND command_json->>'request_id'=request_id::text AND command_json->>'owner'=owner
        AND command_json->'target'->>'memory_id'=memory_id::text
        AND command_json->>'expected_governance_revision'=governance_revision::text
        AND command_json->>'expected_inventory_sha256'=inventory_sha256
        AND jsonb_typeof(command_json->'decisions')='array'
        AND jsonb_array_length(command_json->'decisions')=decision_count
        AND (command_json->>'expires_at')::timestamptz=expires_at) IS TRUE)
);
CREATE INDEX memory_cross_owner_reviews_target_idx
    ON memory_cross_owner_reviews(user_id,instance_id,memory_id,owner,recorded_at);
CREATE TRIGGER immutable_memory_cross_owner_review BEFORE UPDATE OR DELETE
    ON memory_cross_owner_reviews FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

CREATE FUNCTION fence_memory_cross_owner_review() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    latest bigint;
    latest_policy bigint;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'cross-owner review requires read committed';
    END IF;
    PERFORM 1 FROM memory_retention_governance_scopes s
        WHERE s.user_id=NEW.user_id AND s.instance_id=NEW.instance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'cross-owner governance scope unavailable';
    END IF;
    PERFORM 1 FROM historical_recall_revisions h
        WHERE h.user_id=NEW.user_id AND h.instance_id=NEW.instance_id FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'cross-owner historical boundary unavailable';
    END IF;
    SELECT max(revision),max(revision) FILTER (WHERE action='SET_POLICY')
      INTO latest,latest_policy FROM memory_retention_governance_revisions
      WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id;
    NEW.recorded_at=clock_timestamp();
    IF (SELECT count(*) FROM (SELECT 1 FROM memory_cross_owner_reviews r
            WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id LIMIT 256) bounded)>=256
       OR latest IS DISTINCT FROM NEW.governance_revision OR latest_policy IS DISTINCT FROM NEW.policy_revision
       OR NEW.expires_at<=NEW.recorded_at
       OR NOT EXISTS(SELECT 1 FROM events ev JOIN outbox o ON o.event_id=ev.event_id
           WHERE ev.user_id=NEW.user_id AND ev.instance_id=NEW.instance_id AND ev.event_id=NEW.event_id
             AND ev.event_type='memory.cross_owner.review.recorded.v1' AND ev.schema_version=1
             AND ev.trust_level='TRUSTED_PLATFORM' AND ev.correlation_id=NEW.request_id
             AND ev.payload=jsonb_build_object('owner',NEW.owner,'governance_revision',NEW.governance_revision,
                'inventory_sha256',NEW.inventory_sha256,'approval_sha256',NEW.approval_sha256,
                'decision_count',NEW.decision_count,'execution_authorized',false))
       OR EXISTS(SELECT 1 FROM memory_disposition_bundle_consumptions b
            WHERE b.user_id=NEW.user_id AND b.instance_id=NEW.instance_id AND b.memory_id=NEW.memory_id)
       OR EXISTS(SELECT 1 FROM (
            SELECT DISTINCT ON (hold_id) action,memory_id
            FROM memory_retention_governance_revisions
            WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id AND hold_id IS NOT NULL
            ORDER BY hold_id,revision DESC
          ) h WHERE h.action='PLACE_HOLD' AND (h.memory_id IS NULL OR h.memory_id=NEW.memory_id))
       OR EXISTS(SELECT 1 FROM memory_retention_governance_revisions h
            WHERE h.user_id=NEW.user_id AND h.instance_id=NEW.instance_id AND h.hold_id IS NOT NULL
              AND h.revision>NEW.policy_revision AND (h.memory_id IS NULL OR h.memory_id=NEW.memory_id))
       OR NOT EXISTS(SELECT 1 FROM memory_erasure_preparations p
            JOIN memory_erasure_requests e ON e.user_id=p.user_id AND e.instance_id=p.instance_id
               AND e.memory_id=p.memory_id AND e.request_id=p.erasure_request_id
               AND e.requested_version=p.requested_version
            JOIN historical_recall_revisions h ON h.user_id=p.user_id AND h.instance_id=p.instance_id
            JOIN memory_retention_governance_revisions g ON g.user_id=p.user_id AND g.instance_id=p.instance_id
               AND g.revision=NEW.policy_revision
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
              AND extract(epoch FROM NEW.recorded_at-e.recorded_at)>=
                   (g.command_json->>'minimum_request_age_seconds')::integer
              AND NEW.expires_at<=(g.command_json->>'valid_until')::timestamptz)
    THEN
        RAISE EXCEPTION 'cross-owner review governance or prepared boundary changed';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER exact_memory_cross_owner_review BEFORE INSERT ON memory_cross_owner_reviews
    FOR EACH ROW EXECUTE FUNCTION fence_memory_cross_owner_review();
