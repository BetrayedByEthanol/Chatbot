-- F7c3d17b: durable, scoped non-destructive Conversation/Memory exclusion.
-- The immutable remediation receipt is the authoritative exclusion marker.
-- No stored response, delivery ACK, user turn, summary or episode is rewritten.
ALTER TABLE memory_owner_remediation_receipts
    DROP CONSTRAINT remediation_owner_v2,
    DROP CONSTRAINT remediation_outcome_v2,
    DROP CONSTRAINT remediation_owner_shape_v2,
    ADD CONSTRAINT remediation_owner_v3 CHECK(owner IN
        ('EMOTION','RELATIONSHIP','RUNTIME','COGNITION','CONVERSATION','MEMORY')),
    ADD CONSTRAINT remediation_outcome_v3 CHECK(outcome IN
        ('REAPPRAISED','CANCELLED','CANCEL_REQUESTED','EVIDENCE_REJECTED',
         'RESPONSE_EXCLUDED','SUMMARY_EXCLUDED','EPISODE_EXCLUDED')),
    ADD CONSTRAINT remediation_owner_shape_v3 CHECK(
        (owner='RUNTIME' AND outcome IN ('CANCELLED','CANCEL_REQUESTED') AND owner_event_id IS NOT NULL)
        OR (owner IN ('EMOTION','RELATIONSHIP') AND outcome='REAPPRAISED' AND object_id=instance_id AND owner_event_id IS NULL)
        OR (owner='COGNITION' AND outcome='EVIDENCE_REJECTED' AND owner_event_id IS NULL)
        OR (owner='CONVERSATION' AND outcome IN ('RESPONSE_EXCLUDED','SUMMARY_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='MEMORY' AND outcome='EPISODE_EXCLUDED'
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL));

CREATE UNIQUE INDEX remediation_exclusion_once_idx
    ON memory_owner_remediation_receipts(user_id,instance_id,object_id,outcome)
    WHERE owner IN ('CONVERSATION','MEMORY');

-- Read-side marker lookup; typed surface/outcome and scope are both exact.
CREATE FUNCTION conversation_retention_excluded(uid uuid,iid uuid,oid uuid,surface text)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS(SELECT 1 FROM memory_owner_remediation_receipts r
        WHERE r.user_id=uid AND r.instance_id=iid AND r.object_id=oid
          AND r.owner IN ('CONVERSATION','MEMORY')
          AND r.outcome=CASE surface WHEN 'response' THEN 'RESPONSE_EXCLUDED'
                    WHEN 'summary' THEN 'SUMMARY_EXCLUDED' WHEN 'episode' THEN 'EPISODE_EXCLUDED' END)
$$;

-- Exact arrays remain authoritative. Legacy range fallback includes only
-- followup origins delivered into the old range by the summary creation.
CREATE FUNCTION conversation_summary_withdrawn_dependency(uid uuid,iid uuid,sid uuid,mid uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS(SELECT 1 FROM conversation_summaries s
        JOIN memory_source_withdrawals w ON w.user_id=s.user_id AND w.instance_id=s.instance_id
          AND (mid IS NULL OR w.memory_id=mid) AND w.conversation_id=s.conversation_id
        WHERE s.user_id=uid AND s.instance_id=iid AND s.summary_id=sid
          AND CASE WHEN s.source_turn_ids IS NOT NULL THEN w.source_turn_id=ANY(s.source_turn_ids)
            ELSE EXISTS(SELECT 1 FROM conversation_turns t
                    WHERE t.user_id=uid AND t.instance_id=iid AND t.conversation_id=s.conversation_id
                      AND t.turn_id=w.source_turn_id AND t.sequence BETWEEN s.start_sequence AND s.end_sequence)
                 OR EXISTS(SELECT 1 FROM conversation_assistant_followups f
                    JOIN conversation_turns d ON d.turn_id=f.delivery_turn_id AND d.user_id=f.user_id
                        AND d.instance_id=f.instance_id AND d.conversation_id=f.conversation_id
                    WHERE f.user_id=uid AND f.instance_id=iid AND f.conversation_id=s.conversation_id
                      AND f.turn_id=w.source_turn_id AND f.delivered_at<=s.created_at
                      AND d.sequence BETWEEN s.start_sequence AND s.end_sequence)
            END)
$$;

-- Known model-visible raw ancestry is already flattened into source IDs.
-- Memory recall references and predictive lineage carry additional exact
-- scoped links. No semantic matching or caller-selected table names.
CREATE FUNCTION conversation_evidence_withdrawn_dependency(uid uuid,iid uuid,oid uuid,mid uuid,surface text)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT CASE surface
    WHEN 'response' THEN EXISTS(SELECT 1 FROM conversation_responses r
        WHERE r.user_id=uid AND r.instance_id=iid AND r.response_id=oid
          AND EXISTS(SELECT 1 FROM memory_source_withdrawals w
            WHERE w.user_id=uid AND w.instance_id=iid AND w.memory_id=mid
              AND (w.source_turn_id=r.turn_id
                OR EXISTS(SELECT 1 FROM conversation_response_raw_lineage raw
                    WHERE raw.user_id=uid AND raw.instance_id=iid AND raw.response_id=oid
                      AND w.source_turn_id=ANY(raw.source_turn_ids))
                OR EXISTS(SELECT 1 FROM conversation_response_lineage l
                    WHERE l.user_id=uid AND l.instance_id=iid AND l.response_id=oid
                      AND (w.source_turn_id=ANY(l.predictive_source_ids)
                        OR w.source_turn_id=l.subjective_outcome_turn_id OR w.source_turn_id=l.approach_turn_id))
                OR EXISTS(SELECT 1 FROM memory_recall_observations o
                    WHERE o.user_id=uid AND o.instance_id=iid AND o.response_id=oid
                      AND o.evidence_refs @> jsonb_build_array(jsonb_build_object('kind','MEMORY','id',mid::text))))))
    WHEN 'summary' THEN conversation_summary_withdrawn_dependency(uid,iid,oid,mid)
    WHEN 'episode' THEN EXISTS(SELECT 1 FROM memory_episodes e
        WHERE e.user_id=uid AND e.instance_id=iid AND e.episode_id=oid
          AND (EXISTS(SELECT 1 FROM memory_source_withdrawals w WHERE w.user_id=uid AND w.instance_id=iid
                    AND w.memory_id=mid AND w.source_turn_id=e.source_turn_id)
                OR conversation_summary_withdrawn_dependency(uid,iid,e.summary_id,mid)))
    ELSE false END
$$;

CREATE OR REPLACE FUNCTION response_raw_lineage_current(rid uuid,uid uuid,iid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT NOT conversation_retention_excluded(uid,iid,rid,'response')
      AND NOT EXISTS (SELECT 1 FROM conversation_responses r
        WHERE r.response_id=rid AND r.user_id=uid AND r.instance_id=iid
          AND NOT source_not_withdrawn(uid,iid,r.turn_id)) AND NOT EXISTS (
        SELECT 1 FROM conversation_response_raw_lineage raw
        WHERE raw.response_id=rid AND raw.user_id=uid AND raw.instance_id=iid
          AND (raw.legacy_unbound
               OR NOT raw_context_sources_current(uid,iid,raw.conversation_id,raw.source_turn_ids))
    )
$$;

CREATE OR REPLACE FUNCTION response_lineage_derived_text(rid uuid,uid uuid,iid uuid,
                                              excerpt boolean,body text)
RETURNS text LANGUAGE sql AS $$
    SELECT CASE WHEN excerpt THEN '[Saved document excerpts omitted; request fresh recall.]'
           WHEN conversation_retention_excluded(uid,iid,rid,'response')
                OR EXISTS (SELECT 1 FROM conversation_response_lineage l
                        WHERE l.response_id=rid AND l.user_id=uid AND l.instance_id=iid)
                OR entity_response_has_evidence(rid,uid,iid)
           THEN '[Evidence-bearing assistant text omitted; request fresh recall.]'
           ELSE body END;
$$;

CREATE OR REPLACE FUNCTION fence_owner_remediation_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'owner remediation requires read committed';
    END IF;
    PERFORM 1 FROM memory_retention_governance_scopes s
        WHERE s.user_id=NEW.user_id AND s.instance_id=NEW.instance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'owner remediation governance scope unavailable';
    END IF;
    -- Exclusion receipts are themselves durable owner state. Serialize
    -- their append with readers and late evidence commits.
    IF NEW.owner IN ('CONVERSATION','MEMORY') THEN
        PERFORM 1 FROM historical_recall_revisions
            WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'exclusion historical scope unavailable';
        END IF;
    END IF;
    NEW.recorded_at=clock_timestamp();
    IF (SELECT count(*) FROM (SELECT 1 FROM memory_owner_remediation_receipts r
        WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id LIMIT 256) bounded)>=256
        OR (NEW.next_expiry IS NOT NULL AND NEW.next_expiry<=NEW.recorded_at)
        OR NOT EXISTS(SELECT 1 FROM memory_cross_owner_reviews r
            JOIN historical_recall_revisions h ON h.user_id=r.user_id AND h.instance_id=r.instance_id
            WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id AND r.request_id=NEW.review_id
              AND r.principal_id=NEW.principal_id AND r.owner=NEW.owner
              AND r.recorded_at<=NEW.recorded_at AND r.expires_at>NEW.recorded_at
              AND r.governance_revision=(SELECT max(g.revision) FROM memory_retention_governance_revisions g
                    WHERE g.user_id=r.user_id AND g.instance_id=r.instance_id)
              AND h.revision=NEW.historical_revision
              AND h.revision::text=r.command_json->'target'->>'expected_historical_revision'
              AND NOT EXISTS(SELECT 1 FROM memory_disposition_bundle_consumptions b
                    WHERE b.user_id=r.user_id AND b.instance_id=r.instance_id AND b.memory_id=r.memory_id)
              AND EXISTS(SELECT 1 FROM jsonb_array_elements(r.command_json->'decisions') AS d(decision)
                WHERE decision->'identity'->>'object_id'=NEW.object_id::text
                  AND decision->'identity'->>'surface'=CASE NEW.owner
                        WHEN 'EMOTION' THEN 'emotion_state' WHEN 'RELATIONSHIP' THEN 'relationship_state'
                        WHEN 'COGNITION' THEN 'reflection'
                        WHEN 'CONVERSATION' THEN CASE NEW.outcome
                            WHEN 'RESPONSE_EXCLUDED' THEN 'response' ELSE 'summary' END
                        WHEN 'MEMORY' THEN 'episode' ELSE 'operation' END
                  AND decision->>'disposition'=CASE WHEN NEW.owner='RUNTIME'
                    THEN 'CANCEL_OR_REVALIDATE_REQUIRED'
                    WHEN NEW.owner IN ('CONVERSATION','MEMORY') THEN 'EXCLUDE_FROM_RECALL_REQUIRED'
                    ELSE 'REAPPRAISE_OR_REBUILD_REQUIRED' END))
        OR NOT EXISTS(SELECT 1 FROM events e JOIN outbox o ON o.event_id=e.event_id
            WHERE e.user_id=NEW.user_id AND e.instance_id=NEW.instance_id AND e.event_id=NEW.event_id
              AND e.event_type='memory.owner.remediation.recorded.v1' AND e.schema_version=1
              AND e.trust_level='TRUSTED_PLATFORM' AND e.correlation_id=NEW.request_id
              AND e.payload=jsonb_build_object('review_id',NEW.review_id,'owner',NEW.owner,
                    'object_id',NEW.object_id,'approval_sha256',NEW.approval_sha256,
                    'previous_version',NEW.previous_version,'final_version',NEW.final_version,
                    'historical_revision',NEW.historical_revision,'outcome',NEW.outcome,
                    'owner_event_id',NEW.owner_event_id,'execution_authorized',false))
        OR NOT (CASE NEW.owner
            WHEN 'EMOTION' THEN EXISTS(SELECT 1 FROM persona_emotion_state s
                WHERE s.user_id=NEW.user_id AND s.instance_id=NEW.instance_id
                  AND s.version=NEW.final_version AND s.evidence_revision=NEW.historical_revision
                  AND s.evidence_next_expiry IS NOT DISTINCT FROM NEW.next_expiry)
            WHEN 'RELATIONSHIP' THEN EXISTS(SELECT 1 FROM relationship_state s
                WHERE s.user_id=NEW.user_id AND s.instance_id=NEW.instance_id
                  AND s.version=NEW.final_version AND s.evidence_revision=NEW.historical_revision
                  AND s.evidence_next_expiry IS NOT DISTINCT FROM NEW.next_expiry)
            WHEN 'COGNITION' THEN EXISTS(SELECT 1 FROM cognitive_reflections c
                JOIN memory_cross_owner_reviews r ON r.user_id=c.user_id AND r.instance_id=c.instance_id
                  AND r.request_id=NEW.review_id
                WHERE c.user_id=NEW.user_id AND c.instance_id=NEW.instance_id
                  AND c.reflection_id=NEW.object_id AND c.review_version=NEW.final_version
                  AND c.review_status='REJECTED'
                  AND EXISTS(SELECT 1 FROM cognitive_reflection_ancestry(c.user_id,c.instance_id,c.reflection_id) a
                      WHERE a.related_reflection_id IS NULL)
                  AND cognitive_reflection_withdrawn_dependency(c.user_id,c.instance_id,c.reflection_id,r.memory_id))
            WHEN 'CONVERSATION' THEN EXISTS(SELECT 1 FROM memory_cross_owner_reviews r
                WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id AND r.request_id=NEW.review_id
                  AND (SELECT count(*) FROM jsonb_array_elements(r.command_json->'decisions') d(decision)
                        WHERE decision->'identity'->>'object_id'=NEW.object_id::text
                          AND decision->'identity'->>'surface' IN ('response','summary')
                          AND decision->>'disposition'='EXCLUDE_FROM_RECALL_REQUIRED')=1
                  AND conversation_evidence_withdrawn_dependency(NEW.user_id,NEW.instance_id,
                      NEW.object_id,r.memory_id,CASE NEW.outcome
                          WHEN 'RESPONSE_EXCLUDED' THEN 'response' ELSE 'summary' END))
            WHEN 'MEMORY' THEN EXISTS(SELECT 1 FROM memory_cross_owner_reviews r
                WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id AND r.request_id=NEW.review_id
                  AND conversation_evidence_withdrawn_dependency(NEW.user_id,NEW.instance_id,
                      NEW.object_id,r.memory_id,'episode'))
            WHEN 'RUNTIME' THEN EXISTS(SELECT 1 FROM operations o
                JOIN events e ON e.user_id=o.user_id AND e.instance_id=o.instance_id AND e.event_id=NEW.owner_event_id
                WHERE o.user_id=NEW.user_id AND o.instance_id=NEW.instance_id AND o.operation_id=NEW.object_id
                  AND o.version=NEW.final_version AND o.status=NEW.outcome AND o.effect_status='PREPARED'
                  AND o.effect_class IN ('NONE','READ_ONLY')
                  AND e.event_type=CASE NEW.outcome WHEN 'CANCELLED' THEN 'operation.cancelled.v1'
                        ELSE 'operation.cancel_requested.v1' END
                  AND e.schema_version=1 AND e.trust_level='TRUSTED_PLATFORM'
                  AND e.payload->>'operation_id'=NEW.object_id::text
                  AND EXISTS(SELECT 1 FROM outbox ob WHERE ob.event_id=e.event_id))
            ELSE false END)
    THEN
        RAISE EXCEPTION 'owner remediation receipt boundary or effect changed';
    END IF;
    RETURN NEW;
END $$;

-- Advance the same watermark only for new exclusion state; other existing
-- remediation outcomes keep their original historical revision semantics.
CREATE CONSTRAINT TRIGGER historical_recall_owner_exclusion
    AFTER INSERT ON memory_owner_remediation_receipts DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.owner IN ('CONVERSATION','MEMORY'))
    EXECUTE FUNCTION bump_historical_recall_revision();

-- A new episode must not resurrect a withdrawn or explicitly excluded
-- summary, even when its own citation names a still-live turn. Legacy
-- summary input sets also include prior delivered followup origins.
CREATE FUNCTION fence_conversation_retention_derivation() RETURNS trigger LANGUAGE plpgsql VOLATILE AS $$
BEGIN
    IF TG_TABLE_NAME='conversation_summaries' THEN
        IF NEW.source_turn_ids IS NOT NULL THEN
            RETURN NULL;
        END IF;
    END IF;
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id FOR SHARE;
    IF NOT FOUND OR conversation_summary_withdrawn_dependency(
            NEW.user_id,NEW.instance_id,NEW.summary_id,NULL)
        OR conversation_retention_excluded(NEW.user_id,NEW.instance_id,NEW.summary_id,'summary') THEN
        RAISE EXCEPTION 'withdrawn or excluded summary cannot create new derived evidence' USING ERRCODE='P7501';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER zz_retention_summary_derivation
    AFTER INSERT ON conversation_summaries DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_conversation_retention_derivation();
CREATE CONSTRAINT TRIGGER zz_retention_episode_derivation
    AFTER INSERT ON memory_episodes DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_conversation_retention_derivation();
