-- F7c3d17c: scoped non-destructive dialogue and tool evidence exclusion.
-- Receipt identity and owner authorization stay unchanged. Do not rewrite
-- original dialogue text, tool results, operations or delivery acknowledgments.
ALTER TABLE memory_owner_remediation_receipts
    DROP CONSTRAINT remediation_outcome_v3,
    DROP CONSTRAINT remediation_owner_shape_v3,
    ADD CONSTRAINT remediation_outcome_v4 CHECK(outcome IN
        ('REAPPRAISED','CANCELLED','CANCEL_REQUESTED','EVIDENCE_REJECTED',
         'RESPONSE_EXCLUDED','SUMMARY_EXCLUDED','EPISODE_EXCLUDED',
         'THREAD_EXCLUDED','REFERENT_EXCLUDED','PENDING_ACT_EXCLUDED','TOOL_CALL_EXCLUDED','FOLLOWUP_EXCLUDED')),
    ADD CONSTRAINT remediation_owner_shape_v4 CHECK(
        (owner='RUNTIME' AND outcome IN ('CANCELLED','CANCEL_REQUESTED') AND owner_event_id IS NOT NULL)
        OR (owner IN ('EMOTION','RELATIONSHIP') AND outcome='REAPPRAISED' AND object_id=instance_id AND owner_event_id IS NULL)
        OR (owner='COGNITION' AND outcome='EVIDENCE_REJECTED' AND owner_event_id IS NULL)
        OR (owner='CONVERSATION' AND outcome IN ('RESPONSE_EXCLUDED','SUMMARY_EXCLUDED',
            'THREAD_EXCLUDED','REFERENT_EXCLUDED','PENDING_ACT_EXCLUDED','TOOL_CALL_EXCLUDED','FOLLOWUP_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='MEMORY' AND outcome='EPISODE_EXCLUDED'
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL));

CREATE FUNCTION conversation_exclusion_surface(outcome text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE outcome
        WHEN 'RESPONSE_EXCLUDED' THEN 'response' WHEN 'SUMMARY_EXCLUDED' THEN 'summary'
        WHEN 'EPISODE_EXCLUDED' THEN 'episode' WHEN 'THREAD_EXCLUDED' THEN 'thread'
        WHEN 'REFERENT_EXCLUDED' THEN 'referent' WHEN 'PENDING_ACT_EXCLUDED' THEN 'pending_act'
        WHEN 'TOOL_CALL_EXCLUDED' THEN 'tool_call' WHEN 'FOLLOWUP_EXCLUDED' THEN 'followup'
    END
$$;

CREATE OR REPLACE FUNCTION conversation_retention_excluded(uid uuid,iid uuid,oid uuid,surface text)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS(SELECT 1 FROM memory_owner_remediation_receipts r
        WHERE r.user_id=uid AND r.instance_id=iid AND r.object_id=oid
          AND r.owner IN ('CONVERSATION','MEMORY')
          AND conversation_exclusion_surface(r.outcome)=surface)
$$;

CREATE FUNCTION conversation_withdrawn_turns(uid uuid,iid uuid,mid uuid,ids uuid[])
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS(SELECT 1 FROM memory_source_withdrawals w
        WHERE w.user_id=uid AND w.instance_id=iid AND (mid IS NULL OR w.memory_id=mid)
          AND w.source_turn_id=ANY(ids))
$$;

CREATE FUNCTION conversation_response_withdrawn_dependency(uid uuid,iid uuid,oid uuid,mid uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS(SELECT 1 FROM conversation_responses r
        WHERE r.user_id=uid AND r.instance_id=iid AND r.response_id=oid
          AND EXISTS(SELECT 1 FROM memory_source_withdrawals w
            WHERE w.user_id=uid AND w.instance_id=iid AND (mid IS NULL OR w.memory_id=mid)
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
                      AND o.evidence_refs @> jsonb_build_array(jsonb_build_object('kind','MEMORY','id',w.memory_id::text))))))
$$;

CREATE FUNCTION dialogue_tool_withdrawn_dependency(uid uuid,iid uuid,oid uuid,mid uuid,surface text)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT CASE surface
    WHEN 'thread' THEN EXISTS(SELECT 1 FROM dialogue_threads d
        WHERE d.user_id=uid AND d.instance_id=iid AND d.thread_id=oid AND (
          conversation_withdrawn_turns(uid,iid,mid,ARRAY[d.origin_turn_id,d.last_turn_id,d.next_action_turn_id])
          OR EXISTS(SELECT 1 FROM dialogue_turn_links l
             WHERE l.user_id=uid AND l.instance_id=iid AND l.conversation_id=d.conversation_id
               AND l.thread_id=d.thread_id AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[l.turn_id]))
          OR conversation_response_withdrawn_dependency(uid,iid,d.next_action_response_id,mid)
          OR EXISTS(SELECT 1 FROM conversation_intent_signals s
             LEFT JOIN conversation_intent_signals root ON root.signal_id=s.related_signal_id
               AND root.user_id=s.user_id AND root.instance_id=s.instance_id
               AND root.conversation_id=s.conversation_id
             WHERE s.user_id=uid AND s.instance_id=iid AND s.conversation_id=d.conversation_id
               AND s.turn_id=d.origin_turn_id AND d.origin_kind='AUTO_SIGNAL'
               AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[root.turn_id])
                 OR conversation_response_withdrawn_dependency(uid,iid,s.source_response_id,mid)
                 OR conversation_response_withdrawn_dependency(uid,iid,root.source_response_id,mid)))))
    WHEN 'referent' THEN EXISTS(SELECT 1 FROM dialogue_referents r
        WHERE r.user_id=uid AND r.instance_id=iid AND r.referent_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[r.source_turn_id]))
    WHEN 'pending_act' THEN EXISTS(SELECT 1 FROM dialogue_pending_acts a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.act_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.resolution_turn_id])
            OR conversation_response_withdrawn_dependency(uid,iid,a.source_response_id,mid)))
    WHEN 'tool_call' THEN EXISTS(SELECT 1 FROM conversation_tool_calls c
        WHERE c.user_id=uid AND c.instance_id=iid AND c.tool_call_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[c.turn_id]))
    WHEN 'followup' THEN EXISTS(SELECT 1 FROM conversation_assistant_followups f
        WHERE f.user_id=uid AND f.instance_id=iid AND f.tool_call_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[f.turn_id,f.delivery_turn_id]))
    ELSE false END
$$;

CREATE OR REPLACE FUNCTION conversation_evidence_withdrawn_dependency(uid uuid,iid uuid,oid uuid,mid uuid,surface text)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT CASE surface
    WHEN 'response' THEN conversation_response_withdrawn_dependency(uid,iid,oid,mid)
    WHEN 'summary' THEN conversation_summary_withdrawn_dependency(uid,iid,oid,mid)
    WHEN 'episode' THEN EXISTS(SELECT 1 FROM memory_episodes e
        WHERE e.user_id=uid AND e.instance_id=iid AND e.episode_id=oid
          AND (EXISTS(SELECT 1 FROM memory_source_withdrawals w WHERE w.user_id=uid AND w.instance_id=iid
                    AND w.memory_id=mid AND w.source_turn_id=e.source_turn_id)
                OR conversation_summary_withdrawn_dependency(uid,iid,e.summary_id,mid)))
    ELSE dialogue_tool_withdrawn_dependency(uid,iid,oid,mid,surface) END
$$;

-- The conversation revision is the existing CAS fence for a prepared
-- dialogue context, including a thread title whose independent origin is
-- still eligible. Advance it only for these newly excluded owner surfaces.
CREATE FUNCTION dialogue_tool_exclusion_conversation(uid uuid,iid uuid,oid uuid,surface text)
RETURNS uuid LANGUAGE sql STABLE AS $$
    SELECT CASE surface
    WHEN 'thread' THEN (SELECT d.conversation_id FROM dialogue_threads d
        WHERE d.user_id=uid AND d.instance_id=iid AND d.thread_id=oid)
    WHEN 'referent' THEN (SELECT d.conversation_id FROM dialogue_referents d
        WHERE d.user_id=uid AND d.instance_id=iid AND d.referent_id=oid)
    WHEN 'pending_act' THEN (SELECT d.conversation_id FROM dialogue_pending_acts d
        WHERE d.user_id=uid AND d.instance_id=iid AND d.act_id=oid)
    WHEN 'tool_call' THEN (SELECT d.conversation_id FROM conversation_tool_calls d
        WHERE d.user_id=uid AND d.instance_id=iid AND d.tool_call_id=oid)
    WHEN 'followup' THEN (SELECT d.conversation_id FROM conversation_assistant_followups d
        WHERE d.user_id=uid AND d.instance_id=iid AND d.tool_call_id=oid)
    END
$$;

CREATE OR REPLACE FUNCTION fence_owner_remediation_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    affected_conversation uuid;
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
    IF NEW.owner='CONVERSATION' AND conversation_exclusion_surface(NEW.outcome)
        IN ('thread','referent','pending_act','tool_call','followup') THEN
        affected_conversation:=dialogue_tool_exclusion_conversation(
            NEW.user_id,NEW.instance_id,NEW.object_id,conversation_exclusion_surface(NEW.outcome));
        -- No wait while holding historical/governance locks. An ordinary
        -- conversation commit takes its conversation lock first; fail
        -- and retry the exact review if that writer is still in flight.
        PERFORM 1 FROM conversations WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id
            AND conversation_id=affected_conversation FOR UPDATE NOWAIT;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'dialogue exclusion conversation unavailable';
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
                        WHEN 'CONVERSATION' THEN conversation_exclusion_surface(NEW.outcome)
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
                          AND decision->'identity'->>'surface' IN ('response','summary','thread','referent','pending_act','tool_call','followup')
                          AND decision->>'disposition'='EXCLUDE_FROM_RECALL_REQUIRED')=1
                  AND conversation_evidence_withdrawn_dependency(NEW.user_id,NEW.instance_id,
                      NEW.object_id,r.memory_id,conversation_exclusion_surface(NEW.outcome)))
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
    IF affected_conversation IS NOT NULL THEN
        UPDATE conversations SET revision=revision+1,updated_at=clock_timestamp()
        WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id
          AND conversation_id=affected_conversation;
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE VIEW current_dialogue_acts AS
    SELECT a.*,p.source_ids,
           dialogue_response_broad(a.user_id,a.instance_id,a.source_response_id) AS broad_dependency
    FROM dialogue_pending_acts a
    CROSS JOIN LATERAL (SELECT dialogue_response_sources(
        a.user_id,a.instance_id,a.conversation_id,a.source_response_id) AS source_ids) p
    WHERE p.source_ids IS NOT NULL
      AND NOT conversation_retention_excluded(a.user_id,a.instance_id,a.act_id,'pending_act')
      AND NOT conversation_retention_excluded(a.user_id,a.instance_id,a.thread_id,'thread')
      AND (a.resolution_turn_id IS NULL OR source_not_withdrawn(a.user_id,a.instance_id,a.resolution_turn_id));

CREATE OR REPLACE VIEW current_dialogue_threads AS
    SELECT d.thread_id,d.conversation_id,d.user_id,d.instance_id,d.title,
           d.attention_status,d.resolution_status,d.origin_turn_id,d.last_turn_id,
           d.revision,d.created_at,d.updated_at,d.origin_kind,
           CASE WHEN hint.source_ids IS NOT NULL THEN d.next_conversational_action END
                AS next_conversational_action,
           ARRAY(SELECT DISTINCT x FROM unnest(
               COALESCE(s.source_ids,ARRAY[d.origin_turn_id])||
               COALESCE(hint.source_ids,'{}'::uuid[])) x ORDER BY x) AS source_ids,
           (COALESCE(s.broad_dependency,false) OR
            (hint.source_ids IS NOT NULL AND dialogue_response_broad(
                d.user_id,d.instance_id,d.next_action_response_id))) AS broad_dependency
    FROM dialogue_threads d
    -- Select the origin signal for this thread before evaluating lineage.
    -- OFFSET 0 prevents flattening into a database-wide eligibility join.
    LEFT JOIN LATERAL (
        SELECT s.* FROM current_dialogue_intents s
        WHERE s.turn_id=d.origin_turn_id
          AND s.conversation_id=d.conversation_id AND s.user_id=d.user_id
          AND s.instance_id=d.instance_id AND d.origin_kind='AUTO_SIGNAL'
        OFFSET 0
    ) s ON true
    CROSS JOIN LATERAL (SELECT CASE
        WHEN d.next_conversational_action IS NULL OR EXISTS(
            SELECT 1 FROM dialogue_pending_acts a
            WHERE a.user_id=d.user_id AND a.instance_id=d.instance_id AND a.thread_id=d.thread_id
              AND a.source_response_id=d.next_action_response_id
              AND conversation_retention_excluded(a.user_id,a.instance_id,a.act_id,'pending_act'))
            THEN NULL::uuid[]
        WHEN d.next_action_response_id IS NOT NULL THEN dialogue_response_sources(
            d.user_id,d.instance_id,d.conversation_id,d.next_action_response_id)
        WHEN dialogue_turn_current(d.user_id,d.instance_id,d.conversation_id,d.next_action_turn_id)
            THEN ARRAY[d.next_action_turn_id]
        ELSE NULL::uuid[] END AS source_ids) hint
    WHERE dialogue_turn_current(d.user_id,d.instance_id,d.conversation_id,d.origin_turn_id)
      AND (d.origin_kind<>'AUTO_SIGNAL' OR s.signal_id IS NOT NULL)
      AND NOT conversation_retention_excluded(d.user_id,d.instance_id,d.thread_id,'thread');

CREATE OR REPLACE VIEW current_dialogue_referents AS
    SELECT r.*,ARRAY[r.source_turn_id] AS source_ids,false AS broad_dependency
    FROM dialogue_referents r
    WHERE dialogue_turn_current(r.user_id,r.instance_id,r.conversation_id,r.source_turn_id)
      AND NOT conversation_retention_excluded(r.user_id,r.instance_id,r.referent_id,'referent')
      AND NOT conversation_retention_excluded(r.user_id,r.instance_id,r.thread_id,'thread');

-- Delivered copies remain stored and counted in historical chronology.
-- Only this projection may supply reusable follow-up text.
CREATE VIEW current_conversation_followups AS
    SELECT f.* FROM conversation_assistant_followups f
    WHERE NOT conversation_retention_excluded(f.user_id,f.instance_id,f.tool_call_id,'tool_call')
      AND NOT conversation_retention_excluded(f.user_id,f.instance_id,f.tool_call_id,'followup')
      AND source_not_withdrawn(f.user_id,f.instance_id,f.turn_id)
      AND source_not_withdrawn(f.user_id,f.instance_id,f.delivery_turn_id);

-- Same historical fence as 0152/0154: serialized against withdrawal and
-- receipt append, but never across model or provider execution. Preserve
-- ordinary attention demotion, cancellation and terminal operation history.
CREATE FUNCTION fence_dialogue_tool_retention() RETURNS trigger LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    uid uuid;
    iid uuid;
    target uuid;
    parent uuid;
    rid uuid;
    ids uuid[];
    surface text;
BEGIN
    IF TG_TABLE_NAME='conversation_tool_results' THEN
        SELECT c.user_id,c.instance_id,c.tool_call_id,ARRAY[c.turn_id]
          INTO uid,iid,target,ids FROM conversation_tool_calls c
          WHERE c.operation_id=NEW.operation_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'tool result source lineage unavailable at commit';
        END IF;
        surface:='tool_call';
    ELSE
        uid:=NEW.user_id;
        iid:=NEW.instance_id;
        CASE TG_TABLE_NAME
        WHEN 'dialogue_threads' THEN
            IF TG_OP='UPDATE' THEN
                IF NEW.last_turn_id IS NOT DISTINCT FROM OLD.last_turn_id
                   AND NEW.next_action_turn_id IS NOT DISTINCT FROM OLD.next_action_turn_id
                   AND NEW.next_action_response_id IS NOT DISTINCT FROM OLD.next_action_response_id
                   AND NEW.next_conversational_action IS NOT DISTINCT FROM OLD.next_conversational_action
                   AND NEW.title IS NOT DISTINCT FROM OLD.title
                   AND NEW.origin_turn_id IS NOT DISTINCT FROM OLD.origin_turn_id
                   AND (NEW.attention_status<>'FOCUSED' OR OLD.attention_status='FOCUSED')
                   AND NEW.resolution_status=OLD.resolution_status THEN
                    RETURN NULL;
                END IF;
            END IF;
            surface:='thread';
            target:=NEW.thread_id;
            -- Progress is not renewed admission of an unchanged hint.
            -- Keep validating the thread and progress source; validate the
            -- hint separately only when inserted or its text/pins change.
            ids:=ARRAY[NEW.origin_turn_id,NEW.last_turn_id];
            IF TG_OP='INSERT' THEN
                ids:=array_append(ids,NEW.next_action_turn_id);
                rid:=NEW.next_action_response_id;
            ELSIF NEW.next_action_turn_id IS DISTINCT FROM OLD.next_action_turn_id
                OR NEW.next_action_response_id IS DISTINCT FROM OLD.next_action_response_id
                OR (NEW.next_conversational_action IS NOT NULL
                    AND NEW.next_conversational_action IS DISTINCT FROM OLD.next_conversational_action)
            THEN
                ids:=array_append(ids,NEW.next_action_turn_id);
                rid:=NEW.next_action_response_id;
            END IF;
        WHEN 'dialogue_turn_links' THEN
            parent:=NEW.thread_id;
            ids:=ARRAY[NEW.turn_id];
        WHEN 'dialogue_referents' THEN
            surface:='referent';
            target:=NEW.referent_id;
            parent:=NEW.thread_id;
            ids:=ARRAY[NEW.source_turn_id];
        WHEN 'dialogue_pending_acts' THEN
            IF TG_OP='UPDATE' AND NEW.status='CANCELLED' THEN
                -- Explicit cancellation is not renewed evidence.
                RETURN NULL;
            END IF;
            surface:='pending_act';
            target:=NEW.act_id;
            parent:=NEW.thread_id;
            ids:=ARRAY[NEW.resolution_turn_id];
            rid:=NEW.source_response_id;
        WHEN 'conversation_tool_calls' THEN
            IF TG_OP='UPDATE' THEN
                IF NEW.operation_id IS NOT DISTINCT FROM OLD.operation_id
                   AND NEW.turn_id=OLD.turn_id AND NEW.tool_config=OLD.tool_config THEN
                    RETURN NULL;
                END IF;
            END IF;
            surface:='tool_call';
            target:=NEW.tool_call_id;
            ids:=ARRAY[NEW.turn_id];
        WHEN 'conversation_assistant_followups' THEN
            surface:='followup';
            target:=NEW.tool_call_id;
            ids:=ARRAY[NEW.turn_id,NEW.delivery_turn_id];
        ELSE
            RAISE EXCEPTION 'unknown dialogue evidence boundary';
        END CASE;
    END IF;
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=uid AND instance_id=iid FOR SHARE;
    IF NOT FOUND
        OR conversation_withdrawn_turns(uid,iid,NULL,ids)
        OR conversation_retention_excluded(uid,iid,target,surface)
        OR conversation_retention_excluded(uid,iid,parent,'thread')
        OR (surface='followup' AND conversation_retention_excluded(uid,iid,target,'tool_call'))
        OR (surface IN ('pending_act','thread') AND rid IS NOT NULL AND EXISTS(
            SELECT 1 FROM dialogue_pending_acts a
            WHERE a.user_id=uid AND a.instance_id=iid AND a.source_response_id=rid
              AND (surface='pending_act' OR a.thread_id=target)
              AND conversation_retention_excluded(uid,iid,a.act_id,'pending_act')))
        OR (rid IS NOT NULL AND (
            conversation_retention_excluded(uid,iid,rid,'response')
            OR conversation_response_withdrawn_dependency(uid,iid,rid,NULL)))
    THEN
        RAISE EXCEPTION 'withdrawn owner source or excluded dialogue evidence cannot create new evidence'
            USING ERRCODE='P7501';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER zz_dialogue_retention_dialogue_threads
    AFTER INSERT OR UPDATE ON dialogue_threads DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_dialogue_tool_retention();
CREATE CONSTRAINT TRIGGER zz_dialogue_retention_dialogue_turn_links
    AFTER INSERT ON dialogue_turn_links DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_dialogue_tool_retention();
CREATE CONSTRAINT TRIGGER zz_dialogue_retention_dialogue_referents
    AFTER INSERT ON dialogue_referents DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_dialogue_tool_retention();
CREATE CONSTRAINT TRIGGER zz_dialogue_retention_dialogue_pending_acts
    AFTER INSERT OR UPDATE ON dialogue_pending_acts DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_dialogue_tool_retention();
CREATE CONSTRAINT TRIGGER zz_dialogue_retention_conversation_tool_calls
    AFTER INSERT OR UPDATE ON conversation_tool_calls DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_dialogue_tool_retention();
CREATE CONSTRAINT TRIGGER zz_dialogue_retention_conversation_tool_results
    AFTER INSERT ON conversation_tool_results DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_dialogue_tool_retention();
CREATE CONSTRAINT TRIGGER zz_dialogue_retention_conversation_assistant_followups
    AFTER INSERT ON conversation_assistant_followups DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_dialogue_tool_retention();
