-- F7c3d10: reserved, schema-specific payload clearing and terminal
-- nonprocessing dispositions. No existing content or delivery is changed.
ALTER TABLE events
    ADD COLUMN memory_payload_state text NOT NULL DEFAULT 'PRESENT',
    ADD COLUMN memory_payload_disposition_ref uuid,
    ADD CONSTRAINT memory_journal_payload_shape CHECK(
        (memory_payload_state='PRESENT' AND memory_payload_disposition_ref IS NULL)
        OR (memory_payload_state='CLEARED' AND memory_replay_state='RETIRED'
            AND memory_payload_disposition_ref IS NOT NULL
            AND memory_payload_disposition_ref<>memory_replay_disposition_ref
            AND payload IS NULL AND payload_ref IS NULL)),
    ADD CONSTRAINT memory_journal_payload_activation_disabled CHECK(memory_payload_state='PRESENT');

-- PRESENT denotes the original payload contract (including legacy NULL).
-- Only reviewed v1 shapes with authoritative matching lineage may clear.
-- Unknown extra fields or mismatched identities require another review.
-- VOLATILE permits a fresh READ COMMITTED snapshot after a waiting row
-- lock in the transition trigger. Read-only history uses REPEATABLE READ.
CREATE FUNCTION memory_journal_payload_shape_matches(uid uuid,iid uuid,mid uuid,eid uuid)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT memory_direct_journal_event(uid,iid,mid,eid) AND EXISTS (
        SELECT 1 FROM events e
        WHERE e.user_id=uid AND e.instance_id=iid AND e.event_id=eid
          AND e.memory_payload_state='PRESENT' AND jsonb_typeof(e.payload)='object'
          AND (
            (e.event_type='conversation.user_text.received.v1' AND EXISTS (
                SELECT 1 FROM conversation_turns t
                JOIN memory_source_withdrawals w ON w.user_id=t.user_id AND w.instance_id=t.instance_id
                  AND w.conversation_id=t.conversation_id AND w.source_turn_id=t.turn_id
                WHERE t.user_id=uid AND t.instance_id=iid AND w.memory_id=mid
                  AND t.source_input_event_id=eid
                  AND e.payload->>'turn_id'=t.turn_id::text
                  AND e.payload->>'conversation_id'=t.conversation_id::text
                  AND e.payload->>'sequence'=t.sequence::text
                  AND (e.payload-ARRAY['turn_id','conversation_id','sequence','input_modality',
                      'utterance_id','channel_id','captured_at','capture_time_basis'])='{}'::jsonb
            )) OR EXISTS (
                SELECT 1 FROM memory_revisions v
                WHERE v.user_id=uid AND v.instance_id=iid AND v.memory_id=mid
                  AND v.event_id=eid AND e.payload->>'memory_id'=mid::text
                  AND e.payload->>'version'=v.version::text
                  AND (
                    (v.admin_approval_id IS NULL
                      AND e.payload->>'evidence_turn_id'=v.source_turn_id::text
                      AND (e.payload-ARRAY['memory_id','version','evidence_turn_id'])='{}'::jsonb)
                    OR (v.admin_approval_id IS NOT NULL
                      AND e.payload->>'admin_approval_id'=v.admin_approval_id::text
                      AND e.payload->>'expected_version'=(v.version-1)::text
                      AND e.payload->>'approval_source'='AUTHENTICATED_APPLICATION'
                      AND e.payload->'execution_authorized'='false'::jsonb
                      AND ((v.action='CORRECT' AND e.payload->>'evidence_turn_id'=v.source_turn_id::text)
                        OR (v.action='RETRACT' AND e.payload->>'prior_source_turn_id'=v.source_turn_id::text))
                      AND (e.payload-ARRAY['memory_id','version','admin_approval_id','approval_sha256',
                        'approval_source','expected_version','execution_authorized','evidence_turn_id',
                        'prior_source_turn_id'])='{}'::jsonb)
                  )
            )
          )
    )
$$;

CREATE OR REPLACE FUNCTION protect_memory_journal_replay() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.memory_replay_state<>'LIVE' OR NEW.memory_payload_state<>'PRESENT' THEN
            RAISE EXCEPTION 'Memory journal retirement requires existing event';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.memory_replay_state='RETIRED' THEN
        IF TG_OP='UPDATE' THEN
            IF OLD.memory_payload_state='PRESENT' AND NEW.memory_payload_state='CLEARED'
                AND current_setting('transaction_isolation')='read committed'
                AND NEW.payload IS NULL AND NEW.payload_ref IS NULL
                AND (to_jsonb(NEW)-ARRAY['payload','payload_ref','memory_payload_state','memory_payload_disposition_ref'])
                    IS NOT DISTINCT FROM
                    (to_jsonb(OLD)-ARRAY['payload','payload_ref','memory_payload_state','memory_payload_disposition_ref'])
                AND memory_journal_payload_shape_matches(OLD.user_id,OLD.instance_id,OLD.memory_replay_target_id,OLD.event_id)
            THEN
                RETURN NEW;
            END IF;
        END IF;
        RAISE EXCEPTION 'retired Memory journal event is immutable except exact reviewed payload clearing';
    END IF;
    IF TG_OP='DELETE' THEN
        RETURN OLD;
    END IF;
    IF NEW.memory_replay_state='RETIRED' THEN
        IF current_setting('transaction_isolation')<>'read committed'
            OR (to_jsonb(NEW)-ARRAY['memory_replay_state','memory_replay_target_id','memory_replay_disposition_ref'])
               IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['memory_replay_state','memory_replay_target_id','memory_replay_disposition_ref'])
            OR NOT memory_direct_journal_event(OLD.user_id,OLD.instance_id,NEW.memory_replay_target_id,OLD.event_id)
            OR EXISTS(SELECT 1 FROM event_deliveries d WHERE d.event_id=OLD.event_id AND d.status='CLAIMED')
        THEN
            RAISE EXCEPTION 'Memory journal retirement requires exact quiesced event lineage';
        END IF;
    END IF;
    RETURN NEW;
END $$;

-- Existing successful deliveries stay PROCESSED; the new terminal state
-- records explicit nonprocessing, not a synthetic ACK or retry success.
ALTER TABLE event_deliveries
    DROP CONSTRAINT event_deliveries_status_check,
    ADD CONSTRAINT event_deliveries_status_check CHECK(status IN
        ('PENDING','CLAIMED','PROCESSED','RETRY_PENDING','DEFERRED','FAILED','RETIRED')),
    ADD COLUMN retired_from_status text,
    ADD COLUMN retired_at timestamptz,
    ADD COLUMN retirement_disposition_ref uuid,
    ADD CONSTRAINT memory_delivery_terminal_shape CHECK(
        (status<>'RETIRED' AND retired_from_status IS NULL
            AND retired_at IS NULL AND retirement_disposition_ref IS NULL)
        OR (status='RETIRED' AND retired_from_status IS NOT NULL
            AND retired_from_status IN ('PENDING','RETRY_PENDING','DEFERRED','FAILED')
            AND retired_at IS NOT NULL AND retirement_disposition_ref IS NOT NULL
            AND processed_at IS NULL AND worker_id IS NULL AND lease_until IS NULL)),
    ADD CONSTRAINT memory_delivery_terminal_activation_disabled CHECK(status<>'RETIRED');

ALTER TABLE outbox
    ADD COLUMN retired_at timestamptz,
    ADD COLUMN retirement_disposition_ref uuid,
    ADD CONSTRAINT memory_outbox_terminal_shape CHECK(
        (retired_at IS NULL AND retirement_disposition_ref IS NULL)
        OR (retired_at IS NOT NULL AND retirement_disposition_ref IS NOT NULL
            AND dispatched_at IS NULL)),
    ADD CONSTRAINT memory_outbox_terminal_activation_disabled CHECK(retired_at IS NULL);

-- Each disposition must bind an existing exact retired event. A distinct
-- opaque reference is not itself proof of an approved policy or owner.
CREATE FUNCTION require_retired_journal_event(eid uuid,ref uuid) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    state text;
    event_ref uuid;
BEGIN
    SELECT memory_replay_state,memory_replay_disposition_ref INTO state,event_ref
        FROM events WHERE event_id=eid FOR SHARE;
    IF NOT FOUND OR state<>'RETIRED' OR ref IS NULL OR ref=event_ref
        OR current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'terminal disposition requires exact retired event and separate reference';
    END IF;
END $$;

CREATE FUNCTION fence_terminal_delivery_write() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        PERFORM require_live_journal_event(NEW.event_id);
        IF NEW.status='RETIRED' THEN
            RAISE EXCEPTION 'terminal disposition requires existing delivery';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status='RETIRED' THEN
        RAISE EXCEPTION 'terminal delivery disposition is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        PERFORM require_live_journal_event(OLD.event_id);
        RETURN OLD;
    END IF;
    IF NEW.status='RETIRED' THEN
        PERFORM require_retired_journal_event(OLD.event_id,NEW.retirement_disposition_ref);
        IF OLD.status NOT IN ('PENDING','RETRY_PENDING','DEFERRED','FAILED')
            OR OLD.processed_at IS NOT NULL
            OR NEW.retired_from_status IS DISTINCT FROM OLD.status
            OR (to_jsonb(NEW)-ARRAY['status','retired_from_status','retired_at','retirement_disposition_ref','updated_at'])
                IS DISTINCT FROM
                (to_jsonb(OLD)-ARRAY['status','retired_from_status','retired_at','retirement_disposition_ref','updated_at'])
        THEN
            RAISE EXCEPTION 'terminal disposition must preserve exact unprocessed delivery';
        END IF;
        NEW.retired_at=clock_timestamp();
        NEW.updated_at=NEW.retired_at;
        RETURN NEW;
    END IF;
    PERFORM require_live_journal_event(OLD.event_id);
    IF NEW.event_id IS DISTINCT FROM OLD.event_id THEN
        PERFORM require_live_journal_event(NEW.event_id);
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION fence_terminal_outbox_write() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        PERFORM require_live_journal_event(NEW.event_id);
        IF NEW.retired_at IS NOT NULL OR NEW.retirement_disposition_ref IS NOT NULL THEN
            RAISE EXCEPTION 'terminal disposition requires existing outbox row';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.retired_at IS NOT NULL THEN
        RAISE EXCEPTION 'terminal outbox disposition is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        PERFORM require_live_journal_event(OLD.event_id);
        RETURN OLD;
    END IF;
    IF NEW.retirement_disposition_ref IS NOT NULL THEN
        PERFORM require_retired_journal_event(OLD.event_id,NEW.retirement_disposition_ref);
        IF OLD.dispatched_at IS NOT NULL
            OR (to_jsonb(NEW)-ARRAY['retired_at','retirement_disposition_ref'])
                IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['retired_at','retirement_disposition_ref'])
        THEN
            RAISE EXCEPTION 'terminal disposition must preserve exact undispatched outbox row';
        END IF;
        NEW.retired_at=clock_timestamp();
        RETURN NEW;
    END IF;
    PERFORM require_live_journal_event(OLD.event_id);
    IF NEW.event_id IS DISTINCT FROM OLD.event_id THEN
        PERFORM require_live_journal_event(NEW.event_id);
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER fence_retired_event_delivery ON event_deliveries;
DROP TRIGGER fence_retired_event_outbox ON outbox;
CREATE TRIGGER fence_retired_event_delivery BEFORE INSERT OR UPDATE OR DELETE ON event_deliveries
    FOR EACH ROW EXECUTE FUNCTION fence_terminal_delivery_write();
CREATE TRIGGER fence_retired_event_outbox BEFORE INSERT OR UPDATE OR DELETE ON outbox
    FOR EACH ROW EXECUTE FUNCTION fence_terminal_outbox_write();
