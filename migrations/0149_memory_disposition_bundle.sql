-- F7c3d13: exact direct disposition coverage and reserved atomic consumption.
-- No activation of removal, replay retirement or consumption.
CREATE FUNCTION memory_disposition_bundle_events(uid uuid,iid uuid,mid uuid)
RETURNS TABLE(event_id uuid) LANGUAGE sql STABLE AS $$
    SELECT v.event_id FROM memory_revisions v
    JOIN memory_erasure_preparations p ON p.user_id=v.user_id AND p.instance_id=v.instance_id
        AND p.memory_id=v.memory_id AND v.version<=p.requested_version
    WHERE v.user_id=uid AND v.instance_id=iid AND v.memory_id=mid
    UNION
    SELECT t.source_input_event_id FROM memory_source_withdrawals w
    JOIN memory_erasure_preparations p ON p.user_id=w.user_id AND p.instance_id=w.instance_id
        AND p.memory_id=w.memory_id
    JOIN conversation_turns t ON t.user_id=w.user_id AND t.instance_id=w.instance_id
        AND t.conversation_id=w.conversation_id AND t.turn_id=w.source_turn_id
    WHERE w.user_id=uid AND w.instance_id=iid AND w.memory_id=mid
$$;

-- Every required action is an exact kind/object/origin tuple, never an
-- aggregate count or caller-selected table. Processed/dispatched records
-- remain historical success, not terminal nonprocessing dispositions.
CREATE FUNCTION memory_disposition_bundle_required(uid uuid,iid uuid,mid uuid)
RETURNS TABLE(kind text,object_id uuid,candidate_origin text) LANGUAGE sql STABLE AS $$
    SELECT 'DIRECT_MEMORY_REMOVE'::text,mid,''::text
    UNION ALL SELECT 'CANDIDATE_ARCHIVE',c.candidate_id,'EXPLICIT_EXTRACTION'
        FROM memory_extraction_candidates c WHERE c.user_id=uid AND c.instance_id=iid AND c.target_memory_id=mid
    UNION ALL SELECT 'CANDIDATE_ARCHIVE',c.candidate_id,'REVIEWED_MODEL'
        FROM memory_model_candidates c WHERE c.user_id=uid AND c.instance_id=iid AND c.approved_memory_id=mid
    UNION ALL SELECT 'RECEIPT_RETIRE',r.receipt_id,''
        FROM command_receipts r WHERE r.user_id=uid AND r.instance_id=iid
          AND r.result_json->>'memory_id'=mid::text
          AND r.command_type IN ('memory.admit.v1','memory.amend.v1','memory.admin.amend.v1')
    UNION ALL SELECT 'EVENT_RETIRE',e.event_id,'' FROM memory_disposition_bundle_events(uid,iid,mid) e
    UNION ALL SELECT 'EVENT_CLEAR_PAYLOAD',e.event_id,'' FROM memory_disposition_bundle_events(uid,iid,mid) e
    UNION ALL SELECT 'DELIVERY_RETIRE',d.delivery_id,''
        FROM memory_disposition_bundle_events(uid,iid,mid) e JOIN event_deliveries d ON d.event_id=e.event_id
        WHERE d.status<>'PROCESSED'
    UNION ALL SELECT 'OUTBOX_RETIRE',o.outbox_id,''
        FROM memory_disposition_bundle_events(uid,iid,mid) e JOIN outbox o ON o.event_id=e.event_id
        WHERE o.dispatched_at IS NULL
$$;

-- One immutable row contains ALL consumed review identities. The exact
-- prepared identity is unique; no independent per-review consume operation,
-- no partial membership writes or reusable execution ticket.
CREATE TABLE memory_disposition_bundle_consumptions (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    memory_id uuid NOT NULL,
    governance_revision bigint NOT NULL CHECK(governance_revision>=1),
    policy_revision bigint NOT NULL CHECK(policy_revision BETWEEN 1 AND governance_revision),
    review_ids uuid[] NOT NULL,
    command_json jsonb NOT NULL,
    manifest_sha256 text NOT NULL CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
    inventory_sha256 text NOT NULL CHECK(inventory_sha256 ~ '^[0-9a-f]{64}$'),
    reviews_sha256 text NOT NULL CHECK(reviews_sha256 ~ '^[0-9a-f]{64}$'),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,request_id),
    UNIQUE(user_id,instance_id,memory_id),
    FOREIGN KEY(user_id,instance_id,memory_id)
        REFERENCES memory_erasure_preparations(user_id,instance_id,memory_id),
    FOREIGN KEY(user_id,instance_id,governance_revision)
        REFERENCES memory_retention_governance_revisions(user_id,instance_id,revision),
    FOREIGN KEY(user_id,instance_id,policy_revision)
        REFERENCES memory_retention_governance_revisions(user_id,instance_id,revision),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id),
    CHECK(cardinality(review_ids) BETWEEN 1 AND 256 AND array_ndims(review_ids)=1
        AND array_lower(review_ids,1)=1 AND array_position(review_ids,NULL) IS NULL),
    CHECK ((jsonb_typeof(command_json)='object' AND command_json->>'contract_version'='1'
        AND command_json->>'request_id'=request_id::text
        AND command_json->'target'->>'memory_id'=memory_id::text
        AND command_json->>'expected_governance_revision'=governance_revision::text
        AND command_json->'review_ids'=to_jsonb(review_ids)) IS TRUE),
    -- Only a later reviewed owner transaction may replace this barrier.
    CONSTRAINT memory_bundle_consumption_activation_disabled CHECK(false)
);
CREATE TRIGGER immutable_memory_bundle_consumption BEFORE UPDATE OR DELETE
    ON memory_disposition_bundle_consumptions FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

CREATE FUNCTION fence_memory_bundle_consumption() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    latest bigint;
    latest_policy bigint;
    required_count integer;
    matched_count integer;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'bundle consumption requires read committed';
    END IF;
    PERFORM 1 FROM memory_retention_governance_scopes s
        WHERE s.user_id=NEW.user_id AND s.instance_id=NEW.instance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'bundle governance scope unavailable';
    END IF;
    SELECT max(revision),max(revision) FILTER (WHERE action='SET_POLICY')
        INTO latest,latest_policy FROM memory_retention_governance_revisions
        WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id;
    NEW.recorded_at=clock_timestamp();
    IF latest IS DISTINCT FROM NEW.governance_revision OR latest_policy IS DISTINCT FROM NEW.policy_revision
       OR NEW.review_ids IS DISTINCT FROM ARRAY(SELECT DISTINCT x FROM unnest(NEW.review_ids) x ORDER BY x)
       OR NEW.request_id=ANY(NEW.review_ids)
       OR EXISTS(SELECT 1 FROM memory_retention_governance_revisions g
                 WHERE g.user_id=NEW.user_id AND g.instance_id=NEW.instance_id AND g.request_id=NEW.request_id)
       OR EXISTS(SELECT 1 FROM memory_owner_disposition_authorizations a
                 WHERE a.user_id=NEW.user_id AND a.instance_id=NEW.instance_id AND a.request_id=NEW.request_id)
       OR EXISTS(SELECT 1 FROM memory_disposition_bundle_consumptions c
                 WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
                   AND (c.memory_id=NEW.memory_id OR c.review_ids && NEW.review_ids))
       OR EXISTS(SELECT 1 FROM (
            SELECT DISTINCT ON (hold_id) action,memory_id
            FROM memory_retention_governance_revisions
            WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id AND hold_id IS NOT NULL
            ORDER BY hold_id,revision DESC
          ) h WHERE h.action='PLACE_HOLD' AND (h.memory_id IS NULL OR h.memory_id=NEW.memory_id))
       OR NOT EXISTS(SELECT 1 FROM memory_erasure_preparations p
            JOIN memory_erasure_requests e ON e.user_id=p.user_id AND e.instance_id=p.instance_id
               AND e.memory_id=p.memory_id AND e.request_id=p.erasure_request_id
               AND e.requested_version=p.requested_version
            JOIN historical_recall_revisions h ON h.user_id=p.user_id AND h.instance_id=p.instance_id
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
               AND h.revision>=p.fence_revision)
    THEN
        RAISE EXCEPTION 'bundle governance or prepared boundary changed';
    END IF;
    -- Recompute actual set, not just its cardinality. A duplicate object
    -- review cannot substitute for a missing action on a different object.
    SELECT count(*) INTO required_count FROM (
        SELECT 1 FROM memory_disposition_bundle_required(NEW.user_id,NEW.instance_id,NEW.memory_id) LIMIT 257
    ) q;
    IF required_count<>cardinality(NEW.review_ids) THEN
        RAISE EXCEPTION 'bundle disposition coverage incomplete';
    END IF;
    SELECT count(*) INTO matched_count FROM memory_owner_disposition_authorizations a
    WHERE a.user_id=NEW.user_id AND a.instance_id=NEW.instance_id AND a.request_id=ANY(NEW.review_ids)
      AND a.principal_id=NEW.principal_id AND a.memory_id=NEW.memory_id
      AND a.governance_revision=NEW.governance_revision AND a.policy_revision=NEW.policy_revision
      AND a.manifest_sha256=NEW.manifest_sha256 AND a.expires_at>NEW.recorded_at
      AND a.command_json->'target'=NEW.command_json->'target';
    IF matched_count<>required_count OR EXISTS(
        SELECT kind,object_id,candidate_origin
        FROM memory_disposition_bundle_required(NEW.user_id,NEW.instance_id,NEW.memory_id)
        EXCEPT
        SELECT a.kind,a.object_id,coalesce(a.command_json->>'candidate_origin','')
        FROM memory_owner_disposition_authorizations a
        WHERE a.user_id=NEW.user_id AND a.instance_id=NEW.instance_id AND a.request_id=ANY(NEW.review_ids)
    ) THEN
        RAISE EXCEPTION 'bundle exact owner review coverage denied';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER exact_memory_bundle_consumption BEFORE INSERT ON memory_disposition_bundle_consumptions
    FOR EACH ROW EXECUTE FUNCTION fence_memory_bundle_consumption();

-- Existing append triggers have already acquired the scope lock before
-- these alphabetically later triggers run. Prevent later reuse of a
-- consumed bundle identity or new reviews for its exact prepared target.
CREATE FUNCTION fence_bundle_reserved_request() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS(SELECT 1 FROM memory_disposition_bundle_consumptions c
        WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
          AND (c.request_id=NEW.request_id OR
               (TG_TABLE_NAME='memory_owner_disposition_authorizations' AND c.memory_id=NEW.memory_id))) THEN
        RAISE EXCEPTION 'bundle consumption identity already reserved';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER z_bundle_reserved_governance_request BEFORE INSERT ON memory_retention_governance_revisions
    FOR EACH ROW EXECUTE FUNCTION fence_bundle_reserved_request();
CREATE TRIGGER z_bundle_reserved_owner_request BEFORE INSERT ON memory_owner_disposition_authorizations
    FOR EACH ROW EXECUTE FUNCTION fence_bundle_reserved_request();

-- Defense in depth: even a synthetic removal of the row activation CHECK
-- must not permit consumption to commit independently of actual effects.
-- A future migration must replace this with exact owner-effect validation.
CREATE FUNCTION deny_bundle_consumption_commit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'bundle consumption cannot commit without atomic owner effect contract';
END $$;
CREATE CONSTRAINT TRIGGER memory_bundle_effect_commit_disabled
    AFTER INSERT ON memory_disposition_bundle_consumptions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION deny_bundle_consumption_commit();
