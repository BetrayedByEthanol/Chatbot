-- Schema-only compatibility. No existing content is modified; no tombstone
-- can be written by production SQL or an older owner binary. Keep opaque
-- source/identity/event FKs; no slot hash, placeholder content or cascade.
ALTER TABLE memory_records
    ADD COLUMN content_state text NOT NULL DEFAULT 'PRESENT',
    ALTER COLUMN memory_kind DROP NOT NULL,
    ALTER COLUMN subject_key DROP NOT NULL,
    ALTER COLUMN predicate_key DROP NOT NULL,
    ALTER COLUMN value_text DROP NOT NULL,
    ALTER COLUMN confidence DROP NOT NULL,
    ALTER COLUMN epistemic_status DROP NOT NULL,
    ALTER COLUMN privacy_class DROP NOT NULL,
    ALTER COLUMN source_turn_at DROP NOT NULL,
    ALTER COLUMN source_quote DROP NOT NULL,
    ALTER COLUMN source_id DROP NOT NULL,
    ADD CONSTRAINT memory_records_content_shape CHECK(
        (content_state='PRESENT' AND
         memory_kind IS NOT NULL AND
         subject_key IS NOT NULL AND
         predicate_key IS NOT NULL AND
         value_text IS NOT NULL AND
         confidence IS NOT NULL AND
         epistemic_status IS NOT NULL AND
         privacy_class IS NOT NULL AND
         source_turn_at IS NOT NULL AND
         source_quote IS NOT NULL AND
         source_id IS NOT NULL)
        OR (content_state='TOMBSTONE' AND
         memory_kind IS NULL AND
         subject_key IS NULL AND
         predicate_key IS NULL AND
         value_text IS NULL AND
         confidence IS NULL AND
         epistemic_status IS NULL AND
         privacy_class IS NULL AND
         source_turn_at IS NULL AND
         source_quote IS NULL AND
         source_id IS NULL AND record_status='RETRACTED' AND expires_at IS NULL)),
    -- Deliberate activation barrier: a future reviewed migration must
    -- replace this with a separately authorized erasure transition.
    ADD CONSTRAINT memory_records_tombstone_activation_disabled CHECK(content_state='PRESENT');

ALTER TABLE memory_revisions
    ADD COLUMN content_state text NOT NULL DEFAULT 'PRESENT',
    ALTER COLUMN value_text DROP NOT NULL,
    ALTER COLUMN confidence DROP NOT NULL,
    ALTER COLUMN source_turn_at DROP NOT NULL,
    ALTER COLUMN source_quote DROP NOT NULL,
    ALTER COLUMN source_id DROP NOT NULL,
    ADD CONSTRAINT memory_revisions_content_shape CHECK(
        (content_state='PRESENT' AND
         value_text IS NOT NULL AND
         confidence IS NOT NULL AND
         source_turn_at IS NOT NULL AND
         source_quote IS NOT NULL AND
         source_id IS NOT NULL)
        OR (content_state='TOMBSTONE' AND
         value_text IS NULL AND
         confidence IS NULL AND
         source_turn_at IS NULL AND
         source_quote IS NULL AND
         source_id IS NULL)),
    -- Deliberate activation barrier: a future reviewed migration must
    -- replace this with a separately authorized erasure transition.
    ADD CONSTRAINT memory_revisions_tombstone_activation_disabled CHECK(content_state='PRESENT');

-- Existing UNIQUE (scope,kind,subject,predicate) remains the exact live
-- slot arbiter, including ordinary retracted and prepared records. NULL
-- keys of a future tombstone will not occupy a semantic slot.
CREATE FUNCTION protect_content_free_memory_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.content_state='TOMBSTONE' THEN
        RAISE EXCEPTION 'content-free Memory identity or revision is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_content_free_memory_record
    BEFORE UPDATE OR DELETE ON memory_records FOR EACH ROW
    EXECUTE FUNCTION protect_content_free_memory_identity();
CREATE TRIGGER immutable_content_free_memory_revision
    BEFORE UPDATE OR DELETE ON memory_revisions FOR EACH ROW
    EXECUTE FUNCTION protect_content_free_memory_identity();

-- Existing late linked-copy fence is also an identity boundary. A
-- future tombstone must never acquire or relink content-bearing copies.
-- In this increment every existing prepared identity remains frozen.
CREATE OR REPLACE FUNCTION require_unprepared_memory_copy(uid uuid,iid uuid,mid uuid)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF mid IS NULL THEN
        RETURN;
    END IF;
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=uid AND instance_id=iid FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Memory copy scope unavailable';
    END IF;
    IF EXISTS(SELECT 1 FROM memory_erasure_preparations p
              WHERE p.user_id=uid AND p.instance_id=iid AND p.memory_id=mid) THEN
        RAISE EXCEPTION 'prepared Memory copy is frozen pending erasure review';
    END IF;
    IF EXISTS(SELECT 1 FROM memory_records m
              WHERE m.user_id=uid AND m.instance_id=iid AND m.memory_id=mid
                AND m.content_state='TOMBSTONE') THEN
        RAISE EXCEPTION 'content-free Memory identity cannot receive or change linked copies';
    END IF;
END $$;

-- Keep SQL source eligibility exactly aligned with the Python Memory read
-- predicate after adding content_state. Preserve all prior source, scope,
-- entity, dispute and supersession checks from migration 0142.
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
        linked.record_status='ACTIVE' AND linked.content_state='PRESENT' AND linked.privacy_class='NORMAL'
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
        linked.record_status='ACTIVE' AND linked.content_state='PRESENT' AND linked.privacy_class='NORMAL'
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
        linked.record_status='ACTIVE' AND linked.content_state='PRESENT' AND linked.privacy_class='NORMAL'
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
