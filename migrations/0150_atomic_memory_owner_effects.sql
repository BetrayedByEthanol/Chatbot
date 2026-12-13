-- F7c3d14: reserved atomic owner effects. All nine existing activation
-- CHECKs and the unconditional deferred bundle commit denial remain.
-- The staging transaction identity is a server stamp, not a caller token.
ALTER TABLE memory_disposition_bundle_consumptions
    ADD COLUMN staging_transaction_id text NOT NULL DEFAULT (pg_current_xact_id()::text);
CREATE FUNCTION stamp_memory_bundle_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.staging_transaction_id=pg_current_xact_id()::text;
    RETURN NEW;
END $$;
CREATE TRIGGER stamp_memory_bundle_transaction BEFORE INSERT ON memory_disposition_bundle_consumptions
    FOR EACH ROW EXECUTE FUNCTION stamp_memory_bundle_transaction();

CREATE FUNCTION memory_bundle_staged_here(uid uuid,iid uuid,mid uuid)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT current_setting('transaction_isolation')='read committed' AND EXISTS(
        SELECT 1 FROM memory_disposition_bundle_consumptions b
        WHERE b.user_id=uid AND b.instance_id=iid AND b.memory_id=mid
          AND b.staging_transaction_id=pg_current_xact_id()::text)
$$;

-- Permit only the reserved exact content-clearing transition, never a
-- general pending-erasure update, a relink, or a revision change.
CREATE OR REPLACE FUNCTION fence_pending_memory_erasure_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.content_state='PRESENT' AND NEW.content_state='TOMBSTONE'
        AND memory_bundle_staged_here(OLD.user_id,OLD.instance_id,OLD.memory_id)
        AND (to_jsonb(NEW)-ARRAY['content_state','memory_kind','subject_key','predicate_key',
            'value_text','confidence','epistemic_status','privacy_class','source_turn_at',
            'source_quote','source_id','expires_at']) IS NOT DISTINCT FROM
            (to_jsonb(OLD)-ARRAY['content_state','memory_kind','subject_key','predicate_key',
            'value_text','confidence','epistemic_status','privacy_class','source_turn_at',
            'source_quote','source_id','expires_at'])
        AND NEW.memory_kind IS NULL AND NEW.subject_key IS NULL AND NEW.predicate_key IS NULL
        AND NEW.value_text IS NULL AND NEW.confidence IS NULL AND NEW.epistemic_status IS NULL
        AND NEW.privacy_class IS NULL AND NEW.source_turn_at IS NULL AND NEW.source_quote IS NULL
        AND NEW.source_id IS NULL AND NEW.expires_at IS NULL AND NEW.record_status='RETRACTED'
    THEN
        RETURN NEW;
    END IF;
    IF (NEW.memory_id,NEW.user_id,NEW.instance_id,NEW.version,NEW.record_status,
        NEW.memory_kind,NEW.subject_key,NEW.predicate_key,NEW.value_text,NEW.confidence,
        NEW.source_conversation_id,NEW.source_turn_id,NEW.source_turn_at,NEW.source_quote,NEW.source_id)
       IS DISTINCT FROM
       (OLD.memory_id,OLD.user_id,OLD.instance_id,OLD.version,OLD.record_status,
        OLD.memory_kind,OLD.subject_key,OLD.predicate_key,OLD.value_text,OLD.confidence,
        OLD.source_conversation_id,OLD.source_turn_id,OLD.source_turn_at,OLD.source_quote,OLD.source_id)
       AND EXISTS(SELECT 1 FROM memory_erasure_requests e
                  WHERE e.user_id=OLD.user_id AND e.instance_id=OLD.instance_id
                    AND e.memory_id=OLD.memory_id) THEN
        RAISE EXCEPTION 'pending memory erasure identity or revision cannot change';
    END IF;
    RETURN NEW;
END $$;

-- Existing deferred freeze is retained for every ordinary change. A staged
-- exact bundle permits only six linked deletions and exact revision clears.
CREATE OR REPLACE FUNCTION fence_prepared_memory_copy() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    old_mid uuid;
    new_mid uuid;
    link_key text:=TG_ARGV[0];
    origin_name text;
BEGIN
    IF TG_OP='UPDATE' AND NEW IS NOT DISTINCT FROM OLD THEN
        RETURN NULL;
    END IF;
    IF TG_OP<>'INSERT' THEN
        old_mid:=(to_jsonb(OLD)->>link_key)::uuid;
        IF memory_bundle_staged_here(OLD.user_id,OLD.instance_id,old_mid) THEN
            IF TG_OP='DELETE' AND TG_TABLE_NAME IN ('memory_claim_support',
                'memory_meaning_components','memory_meaning_associations','memory_entity_evidence_links') THEN
                RETURN NULL;
            ELSIF TG_OP='DELETE' AND TG_TABLE_NAME IN ('memory_extraction_candidates','memory_model_candidates') THEN
                origin_name:=CASE WHEN TG_TABLE_NAME='memory_extraction_candidates'
                    THEN 'EXPLICIT_EXTRACTION' ELSE 'REVIEWED_MODEL' END;
                IF EXISTS(SELECT 1 FROM memory_candidate_audit a
                    JOIN memory_disposition_bundle_consumptions b ON b.user_id=a.user_id
                        AND b.instance_id=a.instance_id AND b.memory_id=a.target_memory_id
                    JOIN memory_owner_disposition_authorizations r ON r.user_id=b.user_id
                        AND r.instance_id=b.instance_id AND r.request_id=ANY(b.review_ids)
                    WHERE a.user_id=OLD.user_id AND a.instance_id=OLD.instance_id
                      AND a.target_memory_id=old_mid AND a.origin=origin_name
                      AND a.candidate_id=(to_jsonb(OLD)->>'candidate_id')::uuid
                      AND r.kind='CANDIDATE_ARCHIVE' AND r.object_id=a.candidate_id
                      AND r.command_json->>'candidate_origin'=origin_name) THEN
                    RETURN NULL;
                END IF;
            ELSIF TG_OP='UPDATE' AND TG_TABLE_NAME='memory_revisions' THEN
                IF (to_jsonb(OLD)->>'content_state')='PRESENT'
                    AND (to_jsonb(NEW)->>'content_state')='TOMBSTONE'
                    AND (to_jsonb(NEW)-ARRAY['content_state','value_text','confidence',
                        'source_turn_at','source_quote','source_id']) IS NOT DISTINCT FROM
                        (to_jsonb(OLD)-ARRAY['content_state','value_text','confidence',
                        'source_turn_at','source_quote','source_id'])
                    AND NEW.value_text IS NULL AND NEW.confidence IS NULL
                    AND NEW.source_turn_at IS NULL AND NEW.source_quote IS NULL AND NEW.source_id IS NULL
                THEN
                    RETURN NULL;
                END IF;
            END IF;
        END IF;
        PERFORM require_unprepared_memory_copy(OLD.user_id,OLD.instance_id,old_mid);
    END IF;
    IF TG_OP<>'DELETE' THEN
        new_mid:=(to_jsonb(NEW)->>link_key)::uuid;
        IF TG_OP='INSERT' THEN
            PERFORM require_unprepared_memory_copy(NEW.user_id,NEW.instance_id,new_mid);
        ELSIF (NEW.user_id,NEW.instance_id,new_mid) IS DISTINCT FROM
              (OLD.user_id,OLD.instance_id,old_mid) THEN
            PERFORM require_unprepared_memory_copy(NEW.user_id,NEW.instance_id,new_mid);
        END IF;
    END IF;
    RETURN NULL;
END $$;

-- Reserved durable effect receipt; a bundle ID is the sole execution identity.
-- No additional FK enters the eight direct owner relations.
CREATE TABLE memory_owner_removal_effect_receipts (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    bundle_request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    memory_id uuid NOT NULL,
    manifest_sha256 text NOT NULL CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
    bundle_approval_sha256 text NOT NULL CHECK(bundle_approval_sha256 ~ '^[0-9a-f]{64}$'),
    affected_counts jsonb NOT NULL CHECK(jsonb_typeof(affected_counts)='object'),
    disposition_count integer NOT NULL CHECK(disposition_count BETWEEN 1 AND 256),
    previous_historical_revision bigint NOT NULL CHECK(previous_historical_revision>=0),
    final_historical_revision bigint NOT NULL CHECK(final_historical_revision>previous_historical_revision),
    postcondition_sha256 text NOT NULL CHECK(postcondition_sha256 ~ '^[0-9a-f]{64}$'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,bundle_request_id),
    UNIQUE(user_id,instance_id,memory_id),
    FOREIGN KEY(user_id,instance_id,bundle_request_id)
        REFERENCES memory_disposition_bundle_consumptions(user_id,instance_id,request_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id),
    CONSTRAINT memory_owner_effect_receipt_activation_disabled CHECK(false)
);
CREATE TRIGGER immutable_memory_owner_effect_receipt BEFORE UPDATE OR DELETE
    ON memory_owner_removal_effect_receipts FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- Fixed structural postconditions, also usable during offline restore.
-- This does not certify external copies or the exact historical affected-row
-- set by itself; the Python transaction and digest pin the latter.
CREATE FUNCTION memory_owner_effects_match(uid uuid,iid uuid,bid uuid)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT EXISTS(
        SELECT 1 FROM memory_owner_removal_effect_receipts r
        JOIN memory_disposition_bundle_consumptions b ON b.user_id=r.user_id AND b.instance_id=r.instance_id
            AND b.request_id=r.bundle_request_id
        JOIN memory_erasure_preparations p ON p.user_id=b.user_id AND p.instance_id=b.instance_id AND p.memory_id=b.memory_id
        JOIN memory_records m ON m.user_id=p.user_id AND m.instance_id=p.instance_id AND m.memory_id=p.memory_id
        JOIN historical_recall_revisions h ON h.user_id=p.user_id AND h.instance_id=p.instance_id
        JOIN events ev ON ev.event_id=r.event_id AND ev.user_id=r.user_id AND ev.instance_id=r.instance_id
        WHERE r.user_id=uid AND r.instance_id=iid AND r.bundle_request_id=bid
          AND r.memory_id=b.memory_id AND r.principal_id=b.principal_id
          AND r.manifest_sha256=b.manifest_sha256 AND r.manifest_sha256=p.manifest_sha256
          AND r.bundle_approval_sha256=b.approval_sha256 AND r.affected_counts=p.owner_counts
          AND r.disposition_count=cardinality(b.review_ids)
          AND r.previous_historical_revision::text=b.command_json->'target'->>'expected_historical_revision'
          AND h.revision>=r.final_historical_revision
          AND ev.event_type='memory.owner.removal.effects.staged.v1' AND ev.schema_version=1
          AND ev.trust_level='TRUSTED_PLATFORM' AND ev.correlation_id=bid
          AND EXISTS(SELECT 1 FROM outbox o WHERE o.event_id=ev.event_id)
          AND (SELECT count(*) FROM memory_owner_disposition_authorizations a
                WHERE a.user_id=uid AND a.instance_id=iid AND a.request_id=ANY(b.review_ids)
                  AND a.principal_id=b.principal_id AND a.memory_id=b.memory_id
                  AND a.governance_revision=b.governance_revision AND a.policy_revision=b.policy_revision
                  AND a.manifest_sha256=b.manifest_sha256 AND a.command_json->'target'=b.command_json->'target'
                  AND a.recorded_at<=b.recorded_at AND r.recorded_at<a.expires_at)=cardinality(b.review_ids)
          AND ev.payload=jsonb_build_object('postcondition_sha256',r.postcondition_sha256,
            'bundle_approval_sha256',r.bundle_approval_sha256,'final_historical_revision',r.final_historical_revision,
            'execution_authorized',false)
          AND m.version=p.requested_version AND m.record_status='RETRACTED' AND m.content_state='TOMBSTONE'
          AND m.memory_kind IS NULL AND m.subject_key IS NULL AND m.predicate_key IS NULL
          AND m.value_text IS NULL AND m.confidence IS NULL AND m.epistemic_status IS NULL
          AND m.privacy_class IS NULL AND m.source_turn_at IS NULL AND m.source_quote IS NULL
          AND m.source_id IS NULL AND m.expires_at IS NULL
          AND (SELECT count(*) FROM memory_revisions v WHERE v.user_id=uid AND v.instance_id=iid
                AND v.memory_id=b.memory_id)=p.requested_version
          AND NOT EXISTS(SELECT 1 FROM memory_revisions v WHERE v.user_id=uid AND v.instance_id=iid
                AND v.memory_id=b.memory_id AND (v.version<1 OR v.version>p.requested_version
                    OR v.content_state<>'TOMBSTONE' OR v.value_text IS NOT NULL OR v.confidence IS NOT NULL
                    OR v.source_turn_at IS NOT NULL OR v.source_quote IS NOT NULL OR v.source_id IS NOT NULL))
          AND NOT EXISTS(SELECT 1 FROM memory_meaning_associations c WHERE c.user_id=uid AND c.instance_id=iid AND c.memory_id=b.memory_id)
          AND NOT EXISTS(SELECT 1 FROM memory_meaning_components c WHERE c.user_id=uid AND c.instance_id=iid AND c.memory_id=b.memory_id)
          AND NOT EXISTS(SELECT 1 FROM memory_claim_support c WHERE c.user_id=uid AND c.instance_id=iid AND c.memory_id=b.memory_id)
          AND NOT EXISTS(SELECT 1 FROM memory_extraction_candidates c WHERE c.user_id=uid AND c.instance_id=iid AND c.target_memory_id=b.memory_id)
          AND NOT EXISTS(SELECT 1 FROM memory_model_candidates c WHERE c.user_id=uid AND c.instance_id=iid AND c.approved_memory_id=b.memory_id)
          AND NOT EXISTS(SELECT 1 FROM memory_entity_evidence_links c WHERE c.user_id=uid AND c.instance_id=iid AND c.memory_id=b.memory_id)
          AND (SELECT count(*) FROM memory_candidate_audit a WHERE a.user_id=uid AND a.instance_id=iid
                AND a.target_memory_id=b.memory_id AND a.origin='EXPLICIT_EXTRACTION')=(p.owner_counts->>'memory_extraction_candidates')::int
          AND (SELECT count(*) FROM memory_candidate_audit a WHERE a.user_id=uid AND a.instance_id=iid
                AND a.target_memory_id=b.memory_id AND a.origin='REVIEWED_MODEL')=(p.owner_counts->>'memory_model_candidates')::int
          AND NOT EXISTS(SELECT 1 FROM memory_owner_disposition_authorizations a
              WHERE a.user_id=uid AND a.instance_id=iid AND a.request_id=ANY(b.review_ids) AND NOT (
                CASE a.kind
                WHEN 'DIRECT_MEMORY_REMOVE' THEN a.object_id=b.memory_id
                WHEN 'CANDIDATE_ARCHIVE' THEN EXISTS(SELECT 1 FROM memory_candidate_audit c
                    JOIN memory_candidate_identities i ON i.origin=c.origin AND i.candidate_id=c.candidate_id
                        AND i.user_id=c.user_id AND i.instance_id=c.instance_id
                    WHERE c.user_id=uid AND c.instance_id=iid AND c.target_memory_id=b.memory_id
                      AND c.candidate_id=a.object_id AND c.origin=a.command_json->>'candidate_origin')
                WHEN 'RECEIPT_RETIRE' THEN EXISTS(SELECT 1 FROM command_receipts c
                    WHERE c.user_id=uid AND c.instance_id=iid AND c.receipt_id=a.object_id
                      AND c.result_json->>'memory_id'=b.memory_id::text AND c.memory_replay_state='RETIRED'
                      AND c.request_fingerprint IS NULL)
                WHEN 'EVENT_RETIRE' THEN EXISTS(SELECT 1 FROM events e WHERE e.user_id=uid AND e.instance_id=iid
                    AND e.event_id=a.object_id AND e.memory_replay_state='RETIRED'
                    AND e.memory_replay_target_id=b.memory_id AND e.memory_replay_disposition_ref=a.request_id)
                WHEN 'EVENT_CLEAR_PAYLOAD' THEN EXISTS(SELECT 1 FROM events e WHERE e.user_id=uid AND e.instance_id=iid
                    AND e.event_id=a.object_id AND e.memory_payload_state='CLEARED'
                    AND e.memory_payload_disposition_ref=a.request_id AND e.payload IS NULL AND e.payload_ref IS NULL)
                WHEN 'DELIVERY_RETIRE' THEN EXISTS(SELECT 1 FROM event_deliveries d
                    WHERE d.delivery_id=a.object_id AND d.status='RETIRED' AND d.retirement_disposition_ref=a.request_id
                      AND d.processed_at IS NULL AND memory_direct_journal_event(uid,iid,b.memory_id,d.event_id))
                WHEN 'OUTBOX_RETIRE' THEN EXISTS(SELECT 1 FROM outbox o
                    WHERE o.outbox_id=a.object_id AND o.retired_at IS NOT NULL AND o.retirement_disposition_ref=a.request_id
                      AND o.dispatched_at IS NULL AND memory_direct_journal_event(uid,iid,b.memory_id,o.event_id))
                ELSE false END))
          AND NOT EXISTS(SELECT 1 FROM command_receipts c WHERE c.user_id=uid AND c.instance_id=iid
                AND c.result_json->>'memory_id'=b.memory_id::text
                AND c.command_type IN ('memory.admit.v1','memory.amend.v1','memory.admin.amend.v1')
                AND c.memory_replay_state<>'RETIRED')
          AND NOT EXISTS(SELECT 1 FROM memory_disposition_bundle_events(uid,iid,b.memory_id) x
                LEFT JOIN events e ON e.event_id=x.event_id AND e.user_id=uid AND e.instance_id=iid
                WHERE e.event_id IS NULL OR e.memory_replay_state<>'RETIRED' OR e.memory_payload_state<>'CLEARED'
                  OR e.memory_replay_target_id IS DISTINCT FROM b.memory_id)
          AND NOT EXISTS(SELECT 1 FROM memory_disposition_bundle_events(uid,iid,b.memory_id) x
                JOIN event_deliveries d ON d.event_id=x.event_id WHERE d.status NOT IN ('RETIRED','PROCESSED'))
          AND NOT EXISTS(SELECT 1 FROM memory_disposition_bundle_events(uid,iid,b.memory_id) x
                LEFT JOIN outbox o ON o.event_id=x.event_id
                WHERE o.outbox_id IS NULL OR (o.dispatched_at IS NULL AND o.retired_at IS NULL))
    )
$$;

CREATE FUNCTION verify_memory_owner_effect_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT memory_bundle_staged_here(NEW.user_id,NEW.instance_id,NEW.memory_id)
        OR NOT memory_owner_effects_match(NEW.user_id,NEW.instance_id,NEW.bundle_request_id)
        OR NOT EXISTS(SELECT 1 FROM historical_recall_revisions h
            WHERE h.user_id=NEW.user_id AND h.instance_id=NEW.instance_id
              AND h.revision=NEW.final_historical_revision)
        OR NOT EXISTS(SELECT 1 FROM memory_disposition_bundle_consumptions b
            WHERE b.user_id=NEW.user_id AND b.instance_id=NEW.instance_id AND b.request_id=NEW.bundle_request_id
              AND b.governance_revision=(SELECT max(g.revision) FROM memory_retention_governance_revisions g
                    WHERE g.user_id=b.user_id AND g.instance_id=b.instance_id)
              AND NOT EXISTS(SELECT 1 FROM memory_owner_disposition_authorizations a
                    WHERE a.user_id=b.user_id AND a.instance_id=b.instance_id
                      AND a.request_id=ANY(b.review_ids) AND a.expires_at<=clock_timestamp()))
    THEN
        RAISE EXCEPTION 'Memory owner effect receipt postconditions not satisfied';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER memory_owner_effect_receipt_postconditions
    AFTER INSERT ON memory_owner_removal_effect_receipts
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION verify_memory_owner_effect_receipt();
