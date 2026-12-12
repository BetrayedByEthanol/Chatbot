-- Explicit whole-source exclusion, not physical erasure or automatic propagation.
CREATE TABLE memory_source_withdrawals (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    memory_id uuid NOT NULL,
    erasure_request_id uuid NOT NULL,
    requested_version bigint NOT NULL CHECK(requested_version>=1),
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    authorization_ref uuid NOT NULL,
    disposition_ref uuid NOT NULL,
    expected_historical_revision bigint NOT NULL CHECK(expected_historical_revision>=0),
    historical_revision bigint NOT NULL CHECK(historical_revision=expected_historical_revision+1),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,source_turn_id),
    UNIQUE(user_id,instance_id,request_id),
    FOREIGN KEY(conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(user_id,instance_id,memory_id,erasure_request_id,requested_version)
        REFERENCES memory_erasure_requests(user_id,instance_id,memory_id,request_id,requested_version),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_memory_source_withdrawals BEFORE UPDATE OR DELETE
    ON memory_source_withdrawals FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

CREATE FUNCTION source_not_withdrawn(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT NOT EXISTS(SELECT 1 FROM memory_source_withdrawals w
        WHERE w.user_id=uid AND w.instance_id=iid AND w.source_turn_id=sid)
$$;

-- Reuse the current source gates (0062/0064); preserve existing predicates.
-- The expanded Python Memory read predicate and SQL counterpart must agree.
CREATE OR REPLACE FUNCTION entity_turn_current(uid uuid,iid uuid,cid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT source_not_withdrawn(uid,iid,sid) AND NOT EXISTS (
        SELECT 1 FROM memory_entity_revisions rev
        JOIN memory_entities e ON e.entity_id=rev.entity_id
          AND e.user_id=rev.user_id AND e.instance_id=rev.instance_id
        WHERE rev.user_id=uid AND rev.instance_id=iid
          AND rev.source_conversation_id=cid AND rev.source_turn_id=sid
          AND (e.record_status<>'ACTIVE' OR e.privacy_class<>'NORMAL'
               OR e.expires_at<=clock_timestamp()
               OR (rev.version<>e.version AND rev.source_turn_id<>e.relation_source_turn_id))
    ) AND NOT EXISTS (
        SELECT 1 FROM memory_entity_relationship_revisions rev
        JOIN memory_entity_relationships r ON r.relationship_id=rev.relationship_id
          AND r.user_id=rev.user_id AND r.instance_id=rev.instance_id
        JOIN memory_entities s ON s.entity_id=r.subject_entity_id
          AND s.user_id=r.user_id AND s.instance_id=r.instance_id
        JOIN memory_entities o ON o.entity_id=r.object_entity_id
          AND o.user_id=r.user_id AND o.instance_id=r.instance_id
        WHERE rev.user_id=uid AND rev.instance_id=iid
          AND rev.source_conversation_id=cid AND rev.source_turn_id=sid
          AND (rev.version<>r.version OR r.record_status<>'ACTIVE'
               OR s.record_status<>'ACTIVE' OR s.privacy_class<>'NORMAL'
               OR s.expires_at<=clock_timestamp()
               OR o.record_status<>'ACTIVE' OR o.privacy_class<>'NORMAL'
               OR o.expires_at<=clock_timestamp())
    ) AND NOT EXISTS (
        -- Recognition of an existing relation is not another revision.
        -- Its trusted report response records the exact identity/version.
        -- Do not use a stale recognition turn as generic evidence, but do
        -- not invalidate the current owner relation source just because
        -- its original response predates an alias addition.
        SELECT 1 FROM events ev
        JOIN conversation_responses r ON r.response_id::text=ev.payload->>'response_id'
          AND r.user_id=ev.user_id AND r.instance_id=ev.instance_id
        WHERE ev.user_id=uid AND ev.instance_id=iid
          AND r.conversation_id=cid AND r.turn_id=sid
          AND ev.event_type='conversation.response.entity_grounded.v1'
          AND ev.trust_level='TRUSTED_PLATFORM' AND ev.payload->>'status'='KNOWN'
          AND (r.model_id='conversation.entity_report.v1' OR ev.payload->>'entity_report'='true')
          AND NOT EXISTS (SELECT 1 FROM memory_entity_revisions rev
              WHERE rev.user_id=uid AND rev.instance_id=iid
                AND rev.source_conversation_id=cid AND rev.source_turn_id=sid)
          AND NOT EXISTS (SELECT 1 FROM memory_entities e
              WHERE e.user_id=uid AND e.instance_id=iid
                AND e.entity_id::text=ev.payload->>'entity_id'
                AND e.version::text=ev.payload->>'entity_version'
                AND e.record_status='ACTIVE' AND e.privacy_class='NORMAL'
                AND (e.expires_at IS NULL OR e.expires_at>clock_timestamp()))
    ) AND NOT EXISTS (
        SELECT 1 FROM memory_entity_evidence_links l
        JOIN memory_entities e ON e.entity_id=l.entity_id
          AND e.user_id=l.user_id AND e.instance_id=l.instance_id
        WHERE l.user_id=uid AND l.instance_id=iid
          AND l.source_conversation_id=cid AND l.source_turn_id=sid
          AND (e.record_status<>'ACTIVE' OR e.privacy_class<>'NORMAL'
               OR e.expires_at<=clock_timestamp())
    )
$$;

CREATE OR REPLACE FUNCTION raw_context_eligible_turns(uid uuid,iid uuid,cid uuid,ids uuid[])
RETURNS SETOF uuid LANGUAGE sql AS $$
    SELECT t.turn_id FROM conversation_turns t
    WHERE t.user_id=uid AND t.instance_id=iid AND t.conversation_id=cid
      AND t.turn_id=ANY(ids)
      AND (
        (
      source_not_withdrawn(t.user_id,t.instance_id,t.turn_id)
      AND NOT EXISTS (
        SELECT 1 FROM memory_meaning_change_notices notice
        WHERE notice.user_id=t.user_id AND notice.instance_id=t.instance_id
          AND notice.source_turn_id=t.turn_id
      )
      AND NOT EXISTS (
        SELECT 1 FROM explicit_memory_reports report
        LEFT JOIN memory_records linked
          ON linked.user_id=report.user_id AND linked.instance_id=report.instance_id
         AND linked.memory_kind=report.memory_kind
         AND linked.subject_key=report.subject_key AND linked.predicate_key=report.predicate_key
        JOIN conversation_turns origin
          ON origin.turn_id=report.source_turn_id
         AND origin.conversation_id=report.conversation_id
         AND origin.user_id=report.user_id AND origin.instance_id=report.instance_id
        WHERE report.user_id=t.user_id AND report.instance_id=t.instance_id
          AND report.source_turn_id=t.turn_id
          AND (
              (linked.memory_id IS NOT NULL AND (
                  NOT ((
        linked.record_status='ACTIVE' AND linked.privacy_class='NORMAL'
        AND linked.epistemic_status='USER_REPORTED'
        AND (linked.expires_at IS NULL OR linked.expires_at>clock_timestamp())
        AND source_not_withdrawn(linked.user_id,linked.instance_id,linked.source_turn_id)
        AND NOT EXISTS (
        SELECT 1 FROM memory_entity_evidence_links el
        JOIN memory_entities en ON en.entity_id=el.entity_id
          AND en.user_id=el.user_id AND en.instance_id=el.instance_id
        WHERE el.user_id=linked.user_id AND el.instance_id=linked.instance_id
          AND el.source_turn_id=linked.source_turn_id
          AND (en.record_status<>'ACTIVE' OR en.privacy_class<>'NORMAL'
               OR (en.expires_at IS NOT NULL AND en.expires_at<=clock_timestamp()))
    )
        AND NOT EXISTS (
        SELECT 1 FROM memory_entity_relationship_revisions er
        WHERE er.user_id=linked.user_id AND er.instance_id=linked.instance_id
          AND er.source_turn_id=linked.source_turn_id
    )
    ) AND NOT (
      (
        linked.memory_kind='PERSONAL_MEANING' AND linked.subject_key='user'
        AND EXISTS (
            SELECT 1 FROM memory_meaning_change_notices notice
            JOIN conversation_turns n ON n.turn_id=notice.source_turn_id
              AND n.conversation_id=notice.conversation_id
              AND n.user_id=notice.user_id AND n.instance_id=notice.instance_id
            WHERE notice.user_id=linked.user_id AND notice.instance_id=linked.instance_id
              AND notice.predicate_key=linked.predicate_key
              AND n.created_at>=linked.source_turn_at
              -- An identical, owner-validated reconfirmation may resolve
              -- this notice without rewriting the original revision.
              AND NOT EXISTS (
                  SELECT 1 FROM memory_claim_support support
                  JOIN memory_extraction_candidates c
                    ON c.target_memory_id=support.memory_id
                   AND c.target_version=support.version
                   AND c.user_id=support.user_id AND c.instance_id=support.instance_id
                   AND c.conversation_id=support.conversation_id
                   AND c.source_turn_id=support.source_turn_id
                   AND c.source_quote=support.source_quote
                  JOIN conversation_turns confirmed
                    ON confirmed.turn_id=support.source_turn_id
                   AND confirmed.conversation_id=support.conversation_id
                   AND confirmed.user_id=support.user_id AND confirmed.instance_id=support.instance_id
                   AND confirmed.source_input_event_id=c.source_event_id
                  WHERE support.memory_id=linked.memory_id AND support.version=linked.version
                    AND support.user_id=linked.user_id AND support.instance_id=linked.instance_id
                    AND c.status='CORROBORATED' AND c.memory_kind=linked.memory_kind
                    AND c.subject_key=linked.subject_key AND c.predicate_key=linked.predicate_key
                    AND c.value_text=linked.value_text
                    AND confirmed.created_at>n.created_at
              )
        )
    )
      OR EXISTS (
        SELECT 1 FROM memory_extraction_candidates unresolved
        JOIN conversation_turns newer_turn
          ON newer_turn.turn_id=unresolved.source_turn_id
         AND newer_turn.conversation_id=unresolved.conversation_id
         AND newer_turn.user_id=unresolved.user_id
         AND newer_turn.instance_id=unresolved.instance_id
        WHERE unresolved.target_memory_id=linked.memory_id
          AND unresolved.user_id=linked.user_id
          AND unresolved.instance_id=linked.instance_id
          AND unresolved.status='CONFLICT'
          AND newer_turn.created_at>linked.source_turn_at
          AND unresolved.value_text<>linked.value_text
      )
      OR EXISTS (
        SELECT 1 FROM explicit_memory_reports report
        JOIN conversation_turns newer
          ON newer.turn_id=report.source_turn_id
         AND newer.conversation_id=report.conversation_id
         AND newer.user_id=report.user_id AND newer.instance_id=report.instance_id
        WHERE report.user_id=linked.user_id AND report.instance_id=linked.instance_id
          AND report.memory_kind=linked.memory_kind
          AND report.subject_key=linked.subject_key AND report.predicate_key=linked.predicate_key
          AND newer.created_at>linked.source_turn_at
          AND report.value_text<>linked.value_text
      )
    )) OR linked.value_text<>report.value_text
              ))
              OR (report.memory_kind='PERSONAL_MEANING' AND EXISTS (
                  SELECT 1 FROM memory_meaning_change_notices notice
                  JOIN conversation_turns newer ON newer.turn_id=notice.source_turn_id
                    AND newer.conversation_id=notice.conversation_id
                    AND newer.user_id=notice.user_id AND newer.instance_id=notice.instance_id
                  WHERE notice.user_id=report.user_id AND notice.instance_id=report.instance_id
                    AND notice.predicate_key=report.predicate_key
                    AND newer.created_at>=origin.created_at
              ))
              OR EXISTS (
                  SELECT 1 FROM explicit_memory_reports later
                  JOIN conversation_turns newer
                    ON newer.turn_id=later.source_turn_id
                   AND newer.conversation_id=later.conversation_id
                   AND newer.user_id=later.user_id AND newer.instance_id=later.instance_id
                  WHERE later.user_id=report.user_id AND later.instance_id=report.instance_id
                    AND later.memory_kind=report.memory_kind
                    AND later.subject_key=report.subject_key AND later.predicate_key=report.predicate_key
                    AND newer.created_at>origin.created_at
                    AND later.value_text<>report.value_text
              )
          )
      )
    )
        AND NOT EXISTS (
            SELECT 1 FROM memory_revisions mr
            JOIN memory_records linked ON linked.memory_id=mr.memory_id
              AND linked.user_id=mr.user_id AND linked.instance_id=mr.instance_id
            WHERE mr.user_id=t.user_id AND mr.instance_id=t.instance_id
              AND mr.source_conversation_id=t.conversation_id
              AND mr.source_turn_id=t.turn_id
              AND (mr.version<>linked.version OR NOT ((
        linked.record_status='ACTIVE' AND linked.privacy_class='NORMAL'
        AND linked.epistemic_status='USER_REPORTED'
        AND (linked.expires_at IS NULL OR linked.expires_at>clock_timestamp())
        AND source_not_withdrawn(linked.user_id,linked.instance_id,linked.source_turn_id)
        AND NOT EXISTS (
        SELECT 1 FROM memory_entity_evidence_links el
        JOIN memory_entities en ON en.entity_id=el.entity_id
          AND en.user_id=el.user_id AND en.instance_id=el.instance_id
        WHERE el.user_id=linked.user_id AND el.instance_id=linked.instance_id
          AND el.source_turn_id=linked.source_turn_id
          AND (en.record_status<>'ACTIVE' OR en.privacy_class<>'NORMAL'
               OR (en.expires_at IS NOT NULL AND en.expires_at<=clock_timestamp()))
    )
        AND NOT EXISTS (
        SELECT 1 FROM memory_entity_relationship_revisions er
        WHERE er.user_id=linked.user_id AND er.instance_id=linked.instance_id
          AND er.source_turn_id=linked.source_turn_id
    )
    ) AND NOT (
      (
        linked.memory_kind='PERSONAL_MEANING' AND linked.subject_key='user'
        AND EXISTS (
            SELECT 1 FROM memory_meaning_change_notices notice
            JOIN conversation_turns n ON n.turn_id=notice.source_turn_id
              AND n.conversation_id=notice.conversation_id
              AND n.user_id=notice.user_id AND n.instance_id=notice.instance_id
            WHERE notice.user_id=linked.user_id AND notice.instance_id=linked.instance_id
              AND notice.predicate_key=linked.predicate_key
              AND n.created_at>=linked.source_turn_at
              -- An identical, owner-validated reconfirmation may resolve
              -- this notice without rewriting the original revision.
              AND NOT EXISTS (
                  SELECT 1 FROM memory_claim_support support
                  JOIN memory_extraction_candidates c
                    ON c.target_memory_id=support.memory_id
                   AND c.target_version=support.version
                   AND c.user_id=support.user_id AND c.instance_id=support.instance_id
                   AND c.conversation_id=support.conversation_id
                   AND c.source_turn_id=support.source_turn_id
                   AND c.source_quote=support.source_quote
                  JOIN conversation_turns confirmed
                    ON confirmed.turn_id=support.source_turn_id
                   AND confirmed.conversation_id=support.conversation_id
                   AND confirmed.user_id=support.user_id AND confirmed.instance_id=support.instance_id
                   AND confirmed.source_input_event_id=c.source_event_id
                  WHERE support.memory_id=linked.memory_id AND support.version=linked.version
                    AND support.user_id=linked.user_id AND support.instance_id=linked.instance_id
                    AND c.status='CORROBORATED' AND c.memory_kind=linked.memory_kind
                    AND c.subject_key=linked.subject_key AND c.predicate_key=linked.predicate_key
                    AND c.value_text=linked.value_text
                    AND confirmed.created_at>n.created_at
              )
        )
    )
      OR EXISTS (
        SELECT 1 FROM memory_extraction_candidates unresolved
        JOIN conversation_turns newer_turn
          ON newer_turn.turn_id=unresolved.source_turn_id
         AND newer_turn.conversation_id=unresolved.conversation_id
         AND newer_turn.user_id=unresolved.user_id
         AND newer_turn.instance_id=unresolved.instance_id
        WHERE unresolved.target_memory_id=linked.memory_id
          AND unresolved.user_id=linked.user_id
          AND unresolved.instance_id=linked.instance_id
          AND unresolved.status='CONFLICT'
          AND newer_turn.created_at>linked.source_turn_at
          AND unresolved.value_text<>linked.value_text
      )
      OR EXISTS (
        SELECT 1 FROM explicit_memory_reports report
        JOIN conversation_turns newer
          ON newer.turn_id=report.source_turn_id
         AND newer.conversation_id=report.conversation_id
         AND newer.user_id=report.user_id AND newer.instance_id=report.instance_id
        WHERE report.user_id=linked.user_id AND report.instance_id=linked.instance_id
          AND report.memory_kind=linked.memory_kind
          AND report.subject_key=linked.subject_key AND report.predicate_key=linked.predicate_key
          AND newer.created_at>linked.source_turn_at
          AND report.value_text<>linked.value_text
      )
    )))
        )
        AND entity_turn_current(t.user_id,t.instance_id,t.conversation_id,t.turn_id)
    )
$$;

CREATE OR REPLACE FUNCTION extraction_source_current(uid uuid,iid uuid,cid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM conversation_turns t
        WHERE t.user_id=uid AND t.instance_id=iid AND t.conversation_id=cid
          AND t.turn_id=sid
          AND NOT EXISTS (
            SELECT 1 FROM memory_revisions mr
            JOIN memory_records linked ON linked.memory_id=mr.memory_id
              AND linked.user_id=mr.user_id AND linked.instance_id=mr.instance_id
            WHERE mr.user_id=t.user_id AND mr.instance_id=t.instance_id
              AND mr.source_conversation_id=t.conversation_id
              AND mr.source_turn_id=t.turn_id
              AND (mr.version<>linked.version OR NOT ((
        linked.record_status='ACTIVE' AND linked.privacy_class='NORMAL'
        AND linked.epistemic_status='USER_REPORTED'
        AND (linked.expires_at IS NULL OR linked.expires_at>clock_timestamp())
        AND source_not_withdrawn(linked.user_id,linked.instance_id,linked.source_turn_id)
        AND NOT EXISTS (
        SELECT 1 FROM memory_entity_evidence_links el
        JOIN memory_entities en ON en.entity_id=el.entity_id
          AND en.user_id=el.user_id AND en.instance_id=el.instance_id
        WHERE el.user_id=linked.user_id AND el.instance_id=linked.instance_id
          AND el.source_turn_id=linked.source_turn_id
          AND (en.record_status<>'ACTIVE' OR en.privacy_class<>'NORMAL'
               OR (en.expires_at IS NOT NULL AND en.expires_at<=clock_timestamp()))
    )
        AND NOT EXISTS (
        SELECT 1 FROM memory_entity_relationship_revisions er
        WHERE er.user_id=linked.user_id AND er.instance_id=linked.instance_id
          AND er.source_turn_id=linked.source_turn_id
    )
    ) AND NOT (
      (
        linked.memory_kind='PERSONAL_MEANING' AND linked.subject_key='user'
        AND EXISTS (
            SELECT 1 FROM memory_meaning_change_notices notice
            JOIN conversation_turns n ON n.turn_id=notice.source_turn_id
              AND n.conversation_id=notice.conversation_id
              AND n.user_id=notice.user_id AND n.instance_id=notice.instance_id
            WHERE notice.user_id=linked.user_id AND notice.instance_id=linked.instance_id
              AND notice.predicate_key=linked.predicate_key
              AND n.created_at>=linked.source_turn_at
              -- An identical, owner-validated reconfirmation may resolve
              -- this notice without rewriting the original revision.
              AND NOT EXISTS (
                  SELECT 1 FROM memory_claim_support support
                  JOIN memory_extraction_candidates c
                    ON c.target_memory_id=support.memory_id
                   AND c.target_version=support.version
                   AND c.user_id=support.user_id AND c.instance_id=support.instance_id
                   AND c.conversation_id=support.conversation_id
                   AND c.source_turn_id=support.source_turn_id
                   AND c.source_quote=support.source_quote
                  JOIN conversation_turns confirmed
                    ON confirmed.turn_id=support.source_turn_id
                   AND confirmed.conversation_id=support.conversation_id
                   AND confirmed.user_id=support.user_id AND confirmed.instance_id=support.instance_id
                   AND confirmed.source_input_event_id=c.source_event_id
                  WHERE support.memory_id=linked.memory_id AND support.version=linked.version
                    AND support.user_id=linked.user_id AND support.instance_id=linked.instance_id
                    AND c.status='CORROBORATED' AND c.memory_kind=linked.memory_kind
                    AND c.subject_key=linked.subject_key AND c.predicate_key=linked.predicate_key
                    AND c.value_text=linked.value_text
                    AND confirmed.created_at>n.created_at
              )
        )
    )
      OR EXISTS (
        SELECT 1 FROM memory_extraction_candidates unresolved
        JOIN conversation_turns newer_turn
          ON newer_turn.turn_id=unresolved.source_turn_id
         AND newer_turn.conversation_id=unresolved.conversation_id
         AND newer_turn.user_id=unresolved.user_id
         AND newer_turn.instance_id=unresolved.instance_id
        WHERE unresolved.target_memory_id=linked.memory_id
          AND unresolved.user_id=linked.user_id
          AND unresolved.instance_id=linked.instance_id
          AND unresolved.status='CONFLICT'
          AND newer_turn.created_at>linked.source_turn_at
          AND unresolved.value_text<>linked.value_text
      )
      OR EXISTS (
        SELECT 1 FROM explicit_memory_reports report
        JOIN conversation_turns newer
          ON newer.turn_id=report.source_turn_id
         AND newer.conversation_id=report.conversation_id
         AND newer.user_id=report.user_id AND newer.instance_id=report.instance_id
        WHERE report.user_id=linked.user_id AND report.instance_id=linked.instance_id
          AND report.memory_kind=linked.memory_kind
          AND report.subject_key=linked.subject_key AND report.predicate_key=linked.predicate_key
          AND newer.created_at>linked.source_turn_at
          AND report.value_text<>linked.value_text
      )
    )))
        )
        AND entity_turn_current(t.user_id,t.instance_id,t.conversation_id,t.turn_id)
    )
$$;

CREATE OR REPLACE FUNCTION response_raw_lineage_current(rid uuid,uid uuid,iid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT NOT EXISTS (SELECT 1 FROM conversation_responses r
        WHERE r.response_id=rid AND r.user_id=uid AND r.instance_id=iid
          AND NOT source_not_withdrawn(uid,iid,r.turn_id)) AND NOT EXISTS (
        SELECT 1 FROM conversation_response_raw_lineage raw
        WHERE raw.response_id=rid AND raw.user_id=uid AND raw.instance_id=iid
          AND (raw.legacy_unbound
               OR NOT raw_context_sources_current(uid,iid,raw.conversation_id,raw.source_turn_ids))
    )
$$;

-- At the late owner boundary serialize old-source Memory admission against
-- withdrawal using the established historical revision lock. No content
-- deletion, no lock held across inference. Metadata-only review/retraction
-- of existing evidence remains possible.
CREATE FUNCTION fence_withdrawn_memory_source_write() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME='memory_records' AND TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-ARRAY['privacy_class','expires_at','updated_at'])
            IS NOT DISTINCT FROM (to_jsonb(OLD)-ARRAY['privacy_class','expires_at','updated_at'])
            OR NEW.record_status='RETRACTED' THEN
            RETURN NULL;
        END IF;
    END IF;
    IF TG_TABLE_NAME='memory_revisions' THEN
        IF NEW.action='RETRACT' THEN
            RETURN NULL;
        END IF;
    END IF;
    -- The existing revision writers already acquire the exclusive lock.
    -- Candidate-only writes may hold SHARE; do not introduce a lock upgrade.
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id FOR SHARE;
    IF NOT FOUND OR NOT source_not_withdrawn(NEW.user_id,NEW.instance_id,NEW.source_turn_id) THEN
        RAISE EXCEPTION 'withdrawn Memory source cannot create new evidence';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER withdrawn_memory_record_write
    AFTER INSERT OR UPDATE ON memory_records DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_memory_source_write();
CREATE CONSTRAINT TRIGGER withdrawn_memory_revision_write
    AFTER INSERT ON memory_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_memory_source_write();
CREATE CONSTRAINT TRIGGER withdrawn_memory_support_write
    AFTER INSERT ON memory_claim_support DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_memory_source_write();
CREATE CONSTRAINT TRIGGER withdrawn_memory_candidate_write
    AFTER INSERT ON memory_extraction_candidates DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_memory_source_write();
CREATE CONSTRAINT TRIGGER withdrawn_memory_model_candidate_write
    AFTER INSERT ON memory_model_candidates DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_memory_source_write();

CREATE CONSTRAINT TRIGGER withdrawn_entity_revision_write
    AFTER INSERT ON memory_entity_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_memory_source_write();
CREATE CONSTRAINT TRIGGER withdrawn_entity_relationship_write
    AFTER INSERT ON memory_entity_relationship_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_memory_source_write();
CREATE CONSTRAINT TRIGGER withdrawn_entity_evidence_write
    AFTER INSERT ON memory_entity_evidence_links DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_memory_source_write();
