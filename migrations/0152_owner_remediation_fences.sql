-- F7c3d16: explicit withdrawal is a commit-time source boundary for new
-- durable owner evidence. No history rewriting or destructive activation.
-- Lock the existing historical fence, then inspect withdrawal rows with a
-- fresh READ COMMITTED statement snapshot. At stronger isolation a changed
-- fence row causes serialization failure rather than a stale commit.
CREATE FUNCTION require_unwithdrawn_owner_sources(uid uuid,iid uuid,ids uuid[])
RETURNS void LANGUAGE plpgsql VOLATILE AS $$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM unnest(ids) AS s(id) WHERE s.id IS NOT NULL) THEN
        RETURN;
    END IF;
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=uid AND instance_id=iid FOR SHARE;
    IF NOT FOUND OR EXISTS(SELECT 1 FROM memory_source_withdrawals w
        WHERE w.user_id=uid AND w.instance_id=iid AND w.source_turn_id=ANY(ids)) THEN
        RAISE EXCEPTION 'withdrawn owner source cannot create new evidence' USING ERRCODE='P7501';
    END IF;
END $$;

-- Array lineage is authoritative where present; legacy range is a
-- conservative fallback. A new summary of a range with omitted sources
-- is valid when its exact recorded model-visible source array excludes them.
CREATE FUNCTION owner_summary_source_ids(uid uuid,iid uuid,cid uuid,lo bigint,hi bigint,ids uuid[])
RETURNS uuid[] LANGUAGE sql STABLE AS $$
    SELECT coalesce(ids,ARRAY(SELECT t.turn_id FROM conversation_turns t
        WHERE t.user_id=uid AND t.instance_id=iid AND t.conversation_id=cid
          AND t.sequence BETWEEN lo AND hi))
$$;

CREATE FUNCTION owner_job_source_ids(uid uuid,iid uuid,oid uuid)
RETURNS uuid[] LANGUAGE sql STABLE AS $$
    SELECT coalesce(ARRAY(
        SELECT unnest(owner_summary_source_ids(uid,iid,j.conversation_id,
                     j.start_sequence,j.end_sequence,j.source_turn_ids))
        FROM cognitive_jobs j WHERE j.user_id=uid AND j.instance_id=iid AND j.operation_id=oid
        UNION
        SELECT e.source_turn_id FROM cognitive_jobs j JOIN memory_episodes e
          ON e.user_id=j.user_id AND e.instance_id=j.instance_id AND e.episode_id=ANY(j.source_episode_ids)
        WHERE j.user_id=uid AND j.instance_id=iid AND j.operation_id=oid
        UNION
        SELECT unnest(owner_summary_source_ids(uid,iid,s.conversation_id,
                    s.start_sequence,s.end_sequence,s.source_turn_ids))
        FROM cognitive_jobs j JOIN memory_episodes e
          ON e.user_id=j.user_id AND e.instance_id=j.instance_id AND e.episode_id=ANY(j.source_episode_ids)
        JOIN conversation_summaries s ON s.user_id=e.user_id AND s.instance_id=e.instance_id
          AND s.summary_id=e.summary_id
        WHERE j.user_id=uid AND j.instance_id=iid AND j.operation_id=oid
    ),'{}'::uuid[])
$$;

-- Fixed trigger shapes. No arbitrary JSON/path, caller-supplied relation,
-- dynamic deletion, or global lock across model/tool work.
CREATE FUNCTION fence_withdrawn_owner_evidence() RETURNS trigger LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    uid uuid;
    iid uuid;
    ids uuid[];
BEGIN
    IF TG_TABLE_NAME='procedure_template_versions' THEN
        PERFORM require_unwithdrawn_owner_sources(NEW.source_user_id,NEW.source_instance_id,
            ARRAY[NEW.source_turn_id,NEW.approval_turn_id]);
        RETURN NULL;
    END IF;
    IF TG_TABLE_NAME='conversation_tool_results' THEN
        SELECT j.user_id,j.instance_id,ARRAY[j.turn_id] INTO uid,iid,ids
            FROM conversation_tool_calls j WHERE j.operation_id=NEW.operation_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'tool result source lineage unavailable at commit';
        END IF;
        PERFORM require_unwithdrawn_owner_sources(uid,iid,ids);
        RETURN NULL;
    ELSIF TG_TABLE_NAME='procedure_agent_operation_results' THEN
        SELECT j.user_id,j.instance_id,ARRAY[j.source_turn_id,j.approval_turn_id] INTO uid,iid,ids
            FROM procedure_agent_operation_authorizations j WHERE j.operation_id=NEW.operation_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'procedure result source lineage unavailable at commit';
        END IF;
        PERFORM require_unwithdrawn_owner_sources(uid,iid,ids);
        RETURN NULL;
    END IF;
    uid:=NEW.user_id;
    iid:=NEW.instance_id;
    CASE TG_ARGV[0]
    WHEN 'DIRECT' THEN
        ids:=ARRAY[NEW.source_turn_id];
    WHEN 'APPROVAL' THEN
        ids:=ARRAY[NEW.source_turn_id,NEW.approval_turn_id];
    WHEN 'RELATIONSHIP' THEN
        -- Preserve the fact that an interaction occurred; no copied quote,
        -- feedback, preference or mood contribution from a withdrawn source.
        IF NEW.feedback='NONE' AND NEW.source_quote IS NULL THEN
            RETURN NULL;
        END IF;
        ids:=ARRAY[NEW.source_turn_id];
    WHEN 'RESPONSE' THEN
        ids:=ARRAY[NEW.turn_id];
    WHEN 'FOLLOWUP' THEN
        ids:=ARRAY[NEW.turn_id,NEW.delivery_turn_id];
    WHEN 'RAW_RESPONSE' THEN
        IF NOT NEW.reusable THEN
            RETURN NULL;
        END IF;
        SELECT ARRAY[r.turn_id]||NEW.source_turn_ids INTO ids
          FROM conversation_responses r WHERE r.user_id=uid AND r.instance_id=iid
            AND r.response_id=NEW.response_id;
    WHEN 'SUMMARY' THEN
        ids:=owner_summary_source_ids(uid,iid,NEW.conversation_id,
            NEW.start_sequence,NEW.end_sequence,NEW.source_turn_ids);
    WHEN 'EPISODE' THEN
        SELECT ARRAY[NEW.source_turn_id]||owner_summary_source_ids(uid,iid,s.conversation_id,
            s.start_sequence,s.end_sequence,s.source_turn_ids) INTO ids
          FROM conversation_summaries s WHERE s.user_id=uid AND s.instance_id=iid AND s.summary_id=NEW.summary_id;
    WHEN 'COGNITIVE_JOB' THEN
        IF NEW.committed_at IS NULL THEN
            RETURN NULL;
        END IF;
        IF TG_OP='UPDATE' AND OLD.committed_at IS NOT NULL THEN
            RETURN NULL;
        END IF;
        ids:=owner_job_source_ids(uid,iid,NEW.operation_id);
    WHEN 'REFLECTION' THEN
        ids:=ARRAY[NEW.evidence_turn_id]||owner_job_source_ids(uid,iid,NEW.operation_id);
        IF NEW.related_reflection_id IS NOT NULL THEN
            SELECT ids||ARRAY[r.evidence_turn_id]||owner_job_source_ids(uid,iid,r.operation_id)
                INTO ids FROM cognitive_reflections r WHERE r.user_id=uid AND r.instance_id=iid
                    AND r.reflection_id=NEW.related_reflection_id;
        END IF;
    WHEN 'INTENTION' THEN
        IF NEW.reflection_id IS NOT NULL THEN
            SELECT ARRAY[r.evidence_turn_id]||owner_job_source_ids(uid,iid,r.operation_id)
                INTO ids FROM cognitive_reflections r WHERE r.user_id=uid AND r.instance_id=iid
                    AND r.reflection_id=NEW.reflection_id;
        ELSE
            SELECT ARRAY[c.outcome_turn_id]||c.source_turn_ids INTO ids
                FROM cognitive_expectation_comparisons c WHERE c.user_id=uid AND c.instance_id=iid
                    AND c.comparison_id=NEW.comparison_id;
        END IF;
    WHEN 'ARRAY' THEN
        ids:=NEW.source_turn_ids;
    WHEN 'PREDICTION' THEN
        ids:=ARRAY[NEW.commitment_turn_id]||NEW.source_turn_ids;
    WHEN 'COMPARISON' THEN
        ids:=ARRAY[NEW.outcome_turn_id]||NEW.source_turn_ids;
    WHEN 'PREDICTION_RESOLUTION' THEN
        SELECT NEW.outcome_turn_ids||ARRAY[p.commitment_turn_id]||p.source_turn_ids INTO ids
            FROM cognitive_predictions p WHERE p.user_id=uid AND p.instance_id=iid AND p.prediction_id=NEW.prediction_id;
    ELSE
        RAISE EXCEPTION 'unknown withdrawn owner evidence fence';
    END CASE;
    -- Optional absent source fields (e.g. admin-approved Goal origins)
    -- and empty exact source arrays remain governed by their own contracts.
    -- A missing related parent cannot silently suppress a direct source.
    IF ids IS NULL THEN
        RAISE EXCEPTION 'owner source lineage unavailable at commit';
    END IF;
    PERFORM require_unwithdrawn_owner_sources(uid,iid,ids);
    RETURN NULL;
END $$;

-- Names sort after existing historical revision triggers in the same
-- relation; preserve normal owner writes and short deferred lock windows.
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_conversation_responses
    AFTER INSERT ON conversation_responses DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('RESPONSE');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_conversation_assistant_followups
    AFTER INSERT ON conversation_assistant_followups DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('FOLLOWUP');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_conversation_tool_results
    AFTER INSERT ON conversation_tool_results DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('TOOL_RESULT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_procedure_agent_operation_results
    AFTER INSERT ON procedure_agent_operation_results DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('AGENT_RESULT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_dialogue_referents
    AFTER INSERT ON dialogue_referents DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_conversation_response_raw_lineage
    AFTER INSERT ON conversation_response_raw_lineage DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('RAW_RESPONSE');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_conversation_summaries
    AFTER INSERT ON conversation_summaries DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('SUMMARY');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_memory_episodes
    AFTER INSERT ON memory_episodes DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('EPISODE');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_cognitive_jobs
    AFTER INSERT OR UPDATE ON cognitive_jobs DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('COGNITIVE_JOB');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_cognitive_reflections
    AFTER INSERT ON cognitive_reflections DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('REFLECTION');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_cognitive_intentions
    AFTER INSERT ON cognitive_intentions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('INTENTION');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_cognitive_expectation_revisions
    AFTER INSERT ON cognitive_expectation_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('ARRAY');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_cognitive_predictions
    AFTER INSERT ON cognitive_predictions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('PREDICTION');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_cognitive_expectation_comparisons
    AFTER INSERT ON cognitive_expectation_comparisons DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('COMPARISON');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_cognitive_prediction_resolutions
    AFTER INSERT ON cognitive_prediction_resolutions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('PREDICTION_RESOLUTION');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_emotion_appraisals
    AFTER INSERT ON emotion_appraisals DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_relationship_observations
    AFTER INSERT ON relationship_observations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('RELATIONSHIP');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_relationship_preference_revisions
    AFTER INSERT ON relationship_preference_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_goal_records
    AFTER INSERT ON goal_records DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_goal_evidence
    AFTER INSERT ON goal_evidence DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_goal_strategies
    AFTER INSERT ON goal_strategies DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_goal_strategy_selections
    AFTER INSERT ON goal_strategy_selections DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_goal_tasks
    AFTER INSERT ON goal_tasks DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_task_outcome_reports
    AFTER INSERT ON task_outcome_reports DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_task_user_confirmations
    AFTER INSERT ON task_user_confirmations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_task_priority_rules
    AFTER INSERT ON task_priority_rules DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_goal_outcome_assessments
    AFTER INSERT ON goal_outcome_assessments DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_personalized_procedure_revisions
    AFTER INSERT ON personalized_procedure_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_procedure_template_versions
    AFTER INSERT ON procedure_template_versions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('PUBLISHER');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_procedure_runs
    AFTER INSERT ON procedure_runs DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_procedure_run_step_events
    AFTER INSERT ON procedure_run_step_events DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_procedure_agent_operation_authorizations
    AFTER INSERT ON procedure_agent_operation_authorizations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_procedure_run_evaluations
    AFTER INSERT ON procedure_run_evaluations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_procedure_adaptation_proposals
    AFTER INSERT ON procedure_adaptation_proposals DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('DIRECT');
CREATE CONSTRAINT TRIGGER zz_withdrawn_owner_procedure_adaptation_decisions
    AFTER INSERT ON procedure_adaptation_decisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_withdrawn_owner_evidence('APPROVAL');

-- A confirmed reviewed safety effect is not an erasure or execution grant.
-- One effect per exact reviewed snapshot; fresh inventory/review required
-- for subsequent actions. No FK enters the direct Memory owner tables.
CREATE TABLE memory_owner_remediation_receipts (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    review_id uuid NOT NULL,
    owner text NOT NULL CHECK(owner IN ('EMOTION','RELATIONSHIP','RUNTIME')),
    object_id uuid NOT NULL,
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    previous_version bigint NOT NULL CHECK(previous_version>=0),
    final_version bigint NOT NULL CHECK(final_version=previous_version+1),
    historical_revision bigint NOT NULL CHECK(historical_revision>=0),
    next_expiry timestamptz,
    outcome text NOT NULL CHECK(outcome IN ('REAPPRAISED','CANCELLED','CANCEL_REQUESTED')),
    owner_event_id uuid,
    command_json jsonb NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,request_id),
    UNIQUE(user_id,instance_id,review_id),
    FOREIGN KEY(user_id,instance_id,review_id) REFERENCES memory_cross_owner_reviews(user_id,instance_id,request_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(owner_event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id),
    CHECK ((owner='RUNTIME' AND outcome IN ('CANCELLED','CANCEL_REQUESTED') AND owner_event_id IS NOT NULL)
        OR (owner IN ('EMOTION','RELATIONSHIP') AND outcome='REAPPRAISED'
            AND object_id=instance_id AND owner_event_id IS NULL)),
    CHECK ((jsonb_typeof(command_json)='object' AND command_json->>'contract_version'='1'
        AND command_json->>'request_id'=request_id::text AND command_json->>'review_id'=review_id::text
        AND command_json->>'owner'=owner AND command_json->>'object_id'=object_id::text
        AND command_json->>'expected_version'=previous_version::text) IS TRUE)
);
CREATE TRIGGER immutable_memory_owner_remediation BEFORE UPDATE OR DELETE
    ON memory_owner_remediation_receipts FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

CREATE FUNCTION fence_owner_remediation_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'owner remediation requires read committed';
    END IF;
    PERFORM 1 FROM memory_retention_governance_scopes s
        WHERE s.user_id=NEW.user_id AND s.instance_id=NEW.instance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'owner remediation governance scope unavailable';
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
                        WHEN 'EMOTION' THEN 'emotion_state' WHEN 'RELATIONSHIP' THEN 'relationship_state' ELSE 'operation' END
                  AND decision->>'disposition'=CASE WHEN NEW.owner='RUNTIME'
                    THEN 'CANCEL_OR_REVALIDATE_REQUIRED' ELSE 'REAPPRAISE_OR_REBUILD_REQUIRED' END))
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
CREATE TRIGGER exact_memory_owner_remediation BEFORE INSERT ON memory_owner_remediation_receipts
    FOR EACH ROW EXECUTE FUNCTION fence_owner_remediation_receipt();
