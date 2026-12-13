-- F7c3d9: permanent opaque candidate identity reservation; no content
-- removal or live journal retirement. Existing candidate IDs are backfilled
-- while candidate writes are excluded by the migration transaction.
LOCK TABLE memory_extraction_candidates,memory_model_candidates IN SHARE ROW EXCLUSIVE MODE;

CREATE TABLE memory_candidate_identities (
    origin text NOT NULL CHECK(origin IN ('EXPLICIT_EXTRACTION','REVIEWED_MODEL')),
    candidate_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    PRIMARY KEY(origin,candidate_id),
    UNIQUE(origin,candidate_id,user_id,instance_id),
    FOREIGN KEY(user_id,instance_id) REFERENCES persona_instances(user_id,id)
);
INSERT INTO memory_candidate_identities(origin,candidate_id,user_id,instance_id)
    SELECT 'EXPLICIT_EXTRACTION',candidate_id,user_id,instance_id FROM memory_extraction_candidates
    UNION ALL
    SELECT 'REVIEWED_MODEL',candidate_id,user_id,instance_id FROM memory_model_candidates;
CREATE TRIGGER immutable_memory_candidate_identity BEFORE UPDATE OR DELETE
    ON memory_candidate_identities FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- AFTER INSERT runs only for successfully inserted rows, not ordinary
-- ON CONFLICT DO NOTHING redelivery. A unique-index conflict is authoritative
-- even under an old MVCC snapshot or when the new row has another scope.
CREATE FUNCTION reserve_memory_candidate_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO memory_candidate_identities(origin,candidate_id,user_id,instance_id)
        VALUES(TG_ARGV[0],NEW.candidate_id,NEW.user_id,NEW.instance_id);
    RETURN NULL;
END $$;
CREATE FUNCTION protect_memory_candidate_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.candidate_id,NEW.user_id,NEW.instance_id) IS DISTINCT FROM
       (OLD.candidate_id,OLD.user_id,OLD.instance_id) THEN
        RAISE EXCEPTION 'Memory candidate identity and scope are immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER reserve_explicit_candidate_identity AFTER INSERT ON memory_extraction_candidates
    FOR EACH ROW EXECUTE FUNCTION reserve_memory_candidate_identity('EXPLICIT_EXTRACTION');
CREATE TRIGGER reserve_model_candidate_identity AFTER INSERT ON memory_model_candidates
    FOR EACH ROW EXECUTE FUNCTION reserve_memory_candidate_identity('REVIEWED_MODEL');
CREATE TRIGGER protect_explicit_candidate_identity BEFORE UPDATE ON memory_extraction_candidates
    FOR EACH ROW EXECUTE FUNCTION protect_memory_candidate_identity();
CREATE TRIGGER protect_model_candidate_identity BEFORE UPDATE ON memory_model_candidates
    FOR EACH ROW EXECUTE FUNCTION protect_memory_candidate_identity();
ALTER TABLE memory_candidate_audit ADD CONSTRAINT memory_candidate_audit_identity_fk
    FOREIGN KEY(origin,candidate_id,user_id,instance_id)
    REFERENCES memory_candidate_identities(origin,candidate_id,user_id,instance_id);

-- Reserve exact direct journal retirement only; payload, source labels,
-- key and references remain unchanged. No general redaction or replay.
ALTER TABLE events
    ADD COLUMN memory_replay_state text NOT NULL DEFAULT 'LIVE',
    ADD COLUMN memory_replay_target_id uuid,
    ADD COLUMN memory_replay_disposition_ref uuid,
    ADD CONSTRAINT memory_journal_replay_shape CHECK(
        (memory_replay_state='LIVE' AND memory_replay_target_id IS NULL
            AND memory_replay_disposition_ref IS NULL)
        OR (memory_replay_state='RETIRED' AND memory_replay_target_id IS NOT NULL
            AND memory_replay_disposition_ref IS NOT NULL)),
    ADD CONSTRAINT memory_journal_retirement_activation_disabled CHECK(memory_replay_state='LIVE'),
    ADD CONSTRAINT memory_journal_prepared_target_fk
        FOREIGN KEY(user_id,instance_id,memory_replay_target_id)
        REFERENCES memory_erasure_preparations(user_id,instance_id,memory_id);

-- Match typed authoritative links, never generic payload search. A revision
-- event or exact withdrawn source input may be considered. Governance events,
-- unrelated or transitive copies require their own owner disposition.
CREATE FUNCTION memory_direct_journal_event(uid uuid,iid uuid,mid uuid,eid uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS(
        SELECT 1 FROM memory_erasure_preparations p
        JOIN memory_revisions v ON v.user_id=p.user_id AND v.instance_id=p.instance_id
            AND v.memory_id=p.memory_id AND v.version<=p.requested_version
        JOIN events ev ON ev.event_id=v.event_id AND ev.user_id=v.user_id AND ev.instance_id=v.instance_id
        WHERE p.user_id=uid AND p.instance_id=iid AND p.memory_id=mid AND v.event_id=eid
          AND ev.schema_version=1
          AND ((v.action='ADMIT' AND ev.event_type='memory.record.admitted.v1')
            OR (v.action='CORRECT' AND ev.event_type='memory.record.corrected.v1')
            OR (v.action='RETRACT' AND ev.event_type IN ('memory.record.retracted.v1','memory.admin.retracted.v1')))
    ) OR EXISTS(
        SELECT 1 FROM memory_erasure_preparations p
        JOIN memory_source_withdrawals w ON w.user_id=p.user_id AND w.instance_id=p.instance_id
            AND w.memory_id=p.memory_id
        JOIN conversation_turns t ON t.user_id=w.user_id AND t.instance_id=w.instance_id
            AND t.conversation_id=w.conversation_id AND t.turn_id=w.source_turn_id
        JOIN events ev ON ev.event_id=t.source_input_event_id
            AND ev.user_id=t.user_id AND ev.instance_id=t.instance_id
        WHERE p.user_id=uid AND p.instance_id=iid AND p.memory_id=mid AND t.source_input_event_id=eid
          AND ev.schema_version=1 AND ev.event_type='conversation.user_text.received.v1'
          AND ev.trust_level='AUTHENTICATED_USER'
    )
$$;

CREATE FUNCTION protect_memory_journal_replay() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.memory_replay_state<>'LIVE' THEN
            RAISE EXCEPTION 'Memory journal retirement requires existing event';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.memory_replay_state='RETIRED' THEN
        RAISE EXCEPTION 'retired Memory journal event is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        RETURN OLD;
    END IF;
    IF NEW.memory_replay_state='RETIRED' THEN
        -- The UPDATE locks the event before this check. Delivery writers
        -- below take a conflicting SHARE lock. Only fresh READ COMMITTED
        -- checks are allowed; no snapshot-based authorization of retirement.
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
CREATE TRIGGER protect_memory_journal_replay BEFORE INSERT OR UPDATE OR DELETE ON events
    FOR EACH ROW EXECUTE FUNCTION protect_memory_journal_replay();

-- A retired event is not a processed event. Old binaries and direct writes
-- cannot fan it out, claim/retry/ACK it, or remove its ordering evidence.
-- Keep existing rows (including failed or deferred status) unchanged.
CREATE FUNCTION require_live_journal_event(eid uuid) RETURNS void LANGUAGE plpgsql AS $$
DECLARE state text;
BEGIN
    SELECT memory_replay_state INTO state FROM events WHERE event_id=eid FOR SHARE;
    IF NOT FOUND OR state<>'LIVE' THEN
        RAISE EXCEPTION 'journal event is not replay eligible';
    END IF;
END $$;
CREATE FUNCTION fence_journal_delivery_write() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP<>'INSERT' THEN
        PERFORM require_live_journal_event(OLD.event_id);
    END IF;
    IF TG_OP='DELETE' THEN
        RETURN OLD;
    END IF;
    IF TG_OP='INSERT' THEN
        PERFORM require_live_journal_event(NEW.event_id);
    ELSIF NEW.event_id IS DISTINCT FROM OLD.event_id THEN
        PERFORM require_live_journal_event(NEW.event_id);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER fence_retired_event_delivery BEFORE INSERT OR UPDATE OR DELETE ON event_deliveries
    FOR EACH ROW EXECUTE FUNCTION fence_journal_delivery_write();
CREATE TRIGGER fence_retired_event_outbox BEFORE INSERT OR UPDATE OR DELETE ON outbox
    FOR EACH ROW EXECUTE FUNCTION fence_journal_delivery_write();
