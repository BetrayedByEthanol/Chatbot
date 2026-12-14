-- F7c3d17d: owner-reviewed exclusion of exact immutable workflow evidence.
-- Keep approved objectives, plan versions, statuses, results and methods.
ALTER TABLE memory_owner_remediation_receipts
    DROP CONSTRAINT remediation_owner_v3,
    DROP CONSTRAINT remediation_outcome_v4,
    DROP CONSTRAINT remediation_owner_shape_v4,
    ADD CONSTRAINT remediation_owner_v5 CHECK(owner IN
        ('EMOTION','RELATIONSHIP','RUNTIME','COGNITION','CONVERSATION','MEMORY','GOAL','TASK','PROCEDURE')),
    ADD CONSTRAINT remediation_outcome_v5 CHECK(outcome IN
        ('REAPPRAISED','CANCELLED','CANCEL_REQUESTED','EVIDENCE_REJECTED',
         'RESPONSE_EXCLUDED','SUMMARY_EXCLUDED','EPISODE_EXCLUDED',
         'THREAD_EXCLUDED','REFERENT_EXCLUDED','PENDING_ACT_EXCLUDED','TOOL_CALL_EXCLUDED','FOLLOWUP_EXCLUDED',
         'GOAL_EVIDENCE_EXCLUDED','GOAL_ASSESSMENT_EXCLUDED','TASK_OUTCOME_EXCLUDED','TASK_CONFIRMATION_EXCLUDED','STEP_EVENT_EXCLUDED','PROCEDURE_EVALUATION_EXCLUDED','PROCEDURE_PROPOSAL_EXCLUDED')),
    ADD CONSTRAINT remediation_owner_shape_v5 CHECK(
        (owner='RUNTIME' AND outcome IN ('CANCELLED','CANCEL_REQUESTED') AND owner_event_id IS NOT NULL)
        OR (owner IN ('EMOTION','RELATIONSHIP') AND outcome='REAPPRAISED' AND object_id=instance_id AND owner_event_id IS NULL)
        OR (owner='COGNITION' AND outcome='EVIDENCE_REJECTED' AND owner_event_id IS NULL)
        OR (owner='CONVERSATION' AND outcome IN ('RESPONSE_EXCLUDED','SUMMARY_EXCLUDED',
            'THREAD_EXCLUDED','REFERENT_EXCLUDED','PENDING_ACT_EXCLUDED','TOOL_CALL_EXCLUDED','FOLLOWUP_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='MEMORY' AND outcome='EPISODE_EXCLUDED'
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='GOAL' AND outcome IN ('GOAL_EVIDENCE_EXCLUDED','GOAL_ASSESSMENT_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='TASK' AND outcome IN ('TASK_OUTCOME_EXCLUDED','TASK_CONFIRMATION_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='PROCEDURE' AND outcome IN ('STEP_EVENT_EXCLUDED','PROCEDURE_EVALUATION_EXCLUDED','PROCEDURE_PROPOSAL_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL));
DROP INDEX remediation_exclusion_once_idx;
CREATE UNIQUE INDEX remediation_exclusion_once_idx
    ON memory_owner_remediation_receipts(user_id,instance_id,object_id,outcome)
    WHERE owner IN ('CONVERSATION','MEMORY','GOAL','TASK','PROCEDURE');
DROP TRIGGER historical_recall_owner_exclusion ON memory_owner_remediation_receipts;
CREATE CONSTRAINT TRIGGER historical_recall_owner_exclusion
    AFTER INSERT ON memory_owner_remediation_receipts DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.owner IN ('CONVERSATION','MEMORY','GOAL','TASK','PROCEDURE'))
    EXECUTE FUNCTION bump_historical_recall_revision();

CREATE FUNCTION workflow_exclusion_surface(effect text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE effect
        WHEN 'GOAL_EVIDENCE_EXCLUDED' THEN 'goal_evidence'
        WHEN 'GOAL_ASSESSMENT_EXCLUDED' THEN 'goal_assessment'
        WHEN 'TASK_OUTCOME_EXCLUDED' THEN 'task_outcome'
        WHEN 'TASK_CONFIRMATION_EXCLUDED' THEN 'task_confirmation'
        WHEN 'STEP_EVENT_EXCLUDED' THEN 'run_step_event'
        WHEN 'PROCEDURE_EVALUATION_EXCLUDED' THEN 'procedure_evaluation'
        WHEN 'PROCEDURE_PROPOSAL_EXCLUDED' THEN 'procedure_proposal'
    END
$$;

CREATE FUNCTION workflow_retention_excluded(uid uuid,iid uuid,oid uuid,kind text)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS(SELECT 1 FROM memory_owner_remediation_receipts r
        WHERE r.user_id=uid AND r.instance_id=iid AND r.object_id=oid
          AND r.owner IN ('GOAL','TASK','PROCEDURE') AND workflow_exclusion_surface(r.outcome)=kind)
$$;

-- Only fixed, represented evidence edges. Association with a goal, task,
-- or run is not proof of attribution to an individual evidence record.
CREATE FUNCTION workflow_retention_parents(uid uuid,iid uuid,oid uuid,surface_key text)
RETURNS TABLE(surface text,object_id uuid) LANGUAGE sql STABLE AS $$
    SELECT 'goal_evidence'::text,p.evidence_id FROM goal_evidence e
      JOIN events ev ON ev.event_id=e.event_id AND ev.user_id=e.user_id AND ev.instance_id=e.instance_id
      JOIN goal_evidence p ON p.evidence_id::text=ev.payload->>'context_reference_evidence_id'
        AND p.user_id=e.user_id AND p.instance_id=e.instance_id AND p.goal_id=e.goal_id
      WHERE surface_key='goal_evidence' AND e.user_id=uid AND e.instance_id=iid AND e.evidence_id=oid
    UNION ALL
    SELECT 'goal_evidence',p.evidence_id FROM goal_outcome_report_pins p
      WHERE surface_key='goal_assessment' AND p.user_id=uid AND p.instance_id=iid AND p.assessment_id=oid
    UNION ALL
    SELECT 'task_outcome',c.report_id FROM task_user_confirmations c
      WHERE surface_key='task_confirmation' AND c.user_id=uid AND c.instance_id=iid AND c.confirmation_id=oid
    UNION ALL
    SELECT 'run_step_event',p.step_event_id FROM procedure_run_step_events e
      CROSS JOIN LATERAL (
          SELECT prior.step_event_id FROM procedure_run_step_events prior
          WHERE prior.user_id=e.user_id AND prior.instance_id=e.instance_id
            AND prior.run_id=e.run_id AND prior.step_id=e.step_id
            AND prior.step_version<e.step_version AND prior.kind<>'INSTRUCTION_DELIVERED'
          ORDER BY prior.step_version DESC LIMIT 1
      ) p
      WHERE surface_key='run_step_event' AND e.user_id=uid AND e.instance_id=iid AND e.step_event_id=oid
        AND (e.kind='USER_CONFIRMED' OR (e.kind='INSTRUCTION_DELIVERED' AND e.new_status<>'INSTRUCTED'))
    UNION ALL
    SELECT 'run_step_event',p.step_event_id FROM procedure_evaluation_step_evidence p
      WHERE surface_key='procedure_evaluation' AND p.user_id=uid AND p.instance_id=iid AND p.evaluation_id=oid
    UNION ALL
    SELECT 'run_step_event',h.step_event_id FROM procedure_run_evaluations e
      CROSS JOIN LATERAL (
          SELECT DISTINCT ON (s.step_id) s.step_event_id,s.new_status
          FROM procedure_run_step_events s
          WHERE s.user_id=e.user_id AND s.instance_id=e.instance_id AND s.run_id=e.run_id
            AND s.run_version<=e.run_version
          ORDER BY s.step_id,s.step_version DESC
      ) h
      WHERE surface_key='procedure_evaluation' AND e.user_id=uid AND e.instance_id=iid AND e.evaluation_id=oid
        AND h.new_status NOT IN ('NOT_STARTED','NEEDS_REVIEW')
    UNION ALL
    SELECT 'procedure_evaluation',p.evaluation_id FROM procedure_adaptation_proposals p
      WHERE surface_key='procedure_proposal' AND p.user_id=uid AND p.instance_id=iid AND p.proposal_id=oid
$$;

CREATE FUNCTION workflow_retention_direct_withdrawn(uid uuid,iid uuid,oid uuid,mid uuid,kind text)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT CASE kind
    WHEN 'goal_evidence' THEN EXISTS(SELECT 1 FROM goal_evidence a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.evidence_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id])
            OR EXISTS(SELECT 1 FROM events ev JOIN memory_source_withdrawals w
                ON w.user_id=ev.user_id AND w.instance_id=ev.instance_id
                  AND w.source_turn_id::text=ev.payload->>'scope_approval_turn_id'
                WHERE ev.user_id=uid AND ev.instance_id=iid AND ev.event_id=a.event_id
                  AND w.conversation_id=a.source_conversation_id
                  AND (mid IS NULL OR w.memory_id=mid))))
    WHEN 'goal_assessment' THEN EXISTS(SELECT 1 FROM goal_outcome_assessments a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.assessment_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id])))
    WHEN 'task_outcome' THEN EXISTS(SELECT 1 FROM task_outcome_reports a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.report_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id])))
    WHEN 'task_confirmation' THEN EXISTS(SELECT 1 FROM task_user_confirmations a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.confirmation_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id])))
    WHEN 'run_step_event' THEN EXISTS(SELECT 1 FROM procedure_run_step_events a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.step_event_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id])
            OR conversation_response_withdrawn_dependency(uid,iid,a.response_id,mid)
            OR EXISTS(SELECT 1 FROM events ev JOIN conversation_responses r
                  ON r.response_id::text=ev.payload->>'context_reference_response_id'
                 AND r.user_id=ev.user_id AND r.instance_id=ev.instance_id
                WHERE ev.user_id=uid AND ev.instance_id=iid AND ev.event_id=a.event_id
                  AND conversation_response_withdrawn_dependency(uid,iid,r.response_id,mid))))
    WHEN 'procedure_evaluation' THEN EXISTS(SELECT 1 FROM procedure_run_evaluations a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.evaluation_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id])
            OR EXISTS(SELECT 1 FROM events ev JOIN conversation_responses r
                  ON r.response_id::text=ev.payload->>'context_reference_response_id'
                 AND r.user_id=ev.user_id AND r.instance_id=ev.instance_id
                WHERE ev.user_id=uid AND ev.instance_id=iid AND ev.event_id=a.event_id
                  AND conversation_response_withdrawn_dependency(uid,iid,r.response_id,mid))))
    WHEN 'procedure_proposal' THEN EXISTS(SELECT 1 FROM procedure_adaptation_proposals a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.proposal_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id])))
    ELSE false END
$$;

-- Deduplicate even malformed cyclic historical references. Consume at
-- most 257 distinct identities; overflow blocks new evidence, not proof.
CREATE FUNCTION workflow_retention_dependency(uid uuid,iid uuid,oid uuid,mid uuid,kind text)
RETURNS boolean LANGUAGE sql STABLE AS $$
    -- Common no-withdrawal path needs no graph traversal.
    SELECT CASE WHEN mid IS NULL AND NOT EXISTS (
        SELECT 1 FROM memory_source_withdrawals w WHERE w.user_id=uid AND w.instance_id=iid)
      AND NOT EXISTS (
        SELECT 1 FROM memory_owner_remediation_receipts r WHERE r.user_id=uid AND r.instance_id=iid
          AND r.owner IN ('GOAL','TASK','PROCEDURE'))
    THEN false ELSE (
    WITH RECURSIVE ancestry(surface,object_id) AS (
        SELECT kind,oid
        UNION
        SELECT p.surface,p.object_id FROM ancestry a
          CROSS JOIN LATERAL workflow_retention_parents(uid,iid,a.object_id,a.surface) p
    ), bounded AS MATERIALIZED (SELECT * FROM ancestry LIMIT 257)
    SELECT CASE WHEN count(*)>256 THEN mid IS NULL ELSE coalesce(bool_or(
        workflow_retention_direct_withdrawn(uid,iid,a.object_id,mid,a.surface)
        OR (mid IS NULL AND workflow_retention_excluded(uid,iid,a.object_id,a.surface))),false)
    END FROM bounded a)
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
    IF NEW.owner IN ('CONVERSATION','MEMORY','GOAL','TASK','PROCEDURE') THEN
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
                        WHEN 'MEMORY' THEN 'episode'
                        WHEN 'GOAL' THEN workflow_exclusion_surface(NEW.outcome)
                        WHEN 'TASK' THEN workflow_exclusion_surface(NEW.outcome)
                        WHEN 'PROCEDURE' THEN workflow_exclusion_surface(NEW.outcome) ELSE 'operation' END
                  AND decision->>'disposition'=CASE WHEN NEW.owner='RUNTIME'
                    THEN 'CANCEL_OR_REVALIDATE_REQUIRED'
                    WHEN NEW.owner IN ('CONVERSATION','MEMORY','GOAL','TASK','PROCEDURE') THEN 'EXCLUDE_FROM_RECALL_REQUIRED'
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
            WHEN 'GOAL' THEN EXISTS(SELECT 1 FROM memory_cross_owner_reviews r
                WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id AND r.request_id=NEW.review_id
                  AND (SELECT count(*) FROM jsonb_array_elements(r.command_json->'decisions') d(decision)
                        WHERE decision->'identity'->>'object_id'=NEW.object_id::text
                          AND decision->'identity'->>'surface' IN ('goal_evidence','goal_assessment')
                          AND decision->>'disposition'='EXCLUDE_FROM_RECALL_REQUIRED')=1
                  AND workflow_retention_dependency(NEW.user_id,NEW.instance_id,NEW.object_id,
                      r.memory_id,workflow_exclusion_surface(NEW.outcome)))
            WHEN 'TASK' THEN EXISTS(SELECT 1 FROM memory_cross_owner_reviews r
                WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id AND r.request_id=NEW.review_id
                  AND (SELECT count(*) FROM jsonb_array_elements(r.command_json->'decisions') d(decision)
                        WHERE decision->'identity'->>'object_id'=NEW.object_id::text
                          AND decision->'identity'->>'surface' IN ('task_outcome','task_confirmation')
                          AND decision->>'disposition'='EXCLUDE_FROM_RECALL_REQUIRED')=1
                  AND workflow_retention_dependency(NEW.user_id,NEW.instance_id,NEW.object_id,
                      r.memory_id,workflow_exclusion_surface(NEW.outcome)))
            WHEN 'PROCEDURE' THEN EXISTS(SELECT 1 FROM memory_cross_owner_reviews r
                WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id AND r.request_id=NEW.review_id
                  AND (SELECT count(*) FROM jsonb_array_elements(r.command_json->'decisions') d(decision)
                        WHERE decision->'identity'->>'object_id'=NEW.object_id::text
                          AND decision->'identity'->>'surface' IN ('run_step_event','procedure_evaluation','procedure_proposal')
                          AND decision->>'disposition'='EXCLUDE_FROM_RECALL_REQUIRED')=1
                  AND workflow_retention_dependency(NEW.user_id,NEW.instance_id,NEW.object_id,
                      r.memory_id,workflow_exclusion_surface(NEW.outcome)))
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

CREATE OR REPLACE FUNCTION goal_report_reference_current(uid uuid,iid uuid,gid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM goal_evidence e JOIN events ev
          ON ev.event_id=e.event_id AND ev.user_id=e.user_id AND ev.instance_id=e.instance_id
        WHERE e.user_id=uid AND e.instance_id=iid AND e.goal_id=gid AND e.evidence_id=eid
          AND NOT workflow_retention_dependency(uid,iid,eid,NULL,'goal_evidence')
          AND (NOT (ev.payload ? 'context_reference_evidence_id') OR EXISTS (
              SELECT 1 FROM goal_evidence p JOIN events pe
                ON pe.event_id=p.event_id AND pe.user_id=p.user_id AND pe.instance_id=p.instance_id
              JOIN conversation_turns pt ON pt.turn_id=p.source_turn_id
                AND pt.conversation_id=p.source_conversation_id AND pt.user_id=p.user_id AND pt.instance_id=p.instance_id
              JOIN conversation_turns t ON t.turn_id=e.source_turn_id
                AND t.conversation_id=e.source_conversation_id AND t.user_id=e.user_id AND t.instance_id=e.instance_id
              JOIN conversation_responses r ON r.turn_id=pt.turn_id AND r.conversation_id=pt.conversation_id
                AND r.user_id=pt.user_id AND r.instance_id=pt.instance_id
              JOIN command_receipts c ON c.event_id=pe.event_id AND c.user_id=p.user_id
                AND c.instance_id=p.instance_id AND c.command_type='goal.evidence.dialogue.v1'
              WHERE p.goal_id=gid AND p.user_id=uid AND p.instance_id=iid
                AND p.evidence_id::text=ev.payload->>'context_reference_evidence_id'
                AND NOT (pe.payload ? 'context_reference_evidence_id')
                AND pe.event_type='goal.evidence.recorded.v1' AND pe.trust_level='AUTHENTICATED_USER'
                AND p.goal_version+1=e.goal_version AND pt.conversation_id=t.conversation_id
                AND pt.sequence+1=t.sequence AND pt.selection_generation=t.selection_generation
                AND r.selection_generation=t.selection_generation AND r.delivery_status='DELIVERED'
                AND r.delivered_at<=t.created_at AND t.created_at<=r.delivered_at+interval '1 day'
                AND workflow_source_current(uid,iid,p.source_conversation_id,p.source_turn_id,NULL)
                AND workflow_source_current(uid,iid,e.source_conversation_id,e.source_turn_id,NULL)
          ))
    )
$$;

CREATE OR REPLACE FUNCTION goal_evidence_current(uid uuid,iid uuid,gid uuid,eids uuid[])
RETURNS boolean LANGUAGE sql AS $$
    SELECT cardinality(eids)=(SELECT count(*) FROM goal_evidence e
      WHERE e.user_id=uid AND e.instance_id=iid AND e.goal_id=gid
        AND e.evidence_id=ANY(eids)
        AND dialogue_turn_current(e.user_id,e.instance_id,e.source_conversation_id,e.source_turn_id)
        AND goal_report_reference_current(uid,iid,gid,e.evidence_id))
$$;

CREATE OR REPLACE FUNCTION goal_evidence_current(uid uuid,iid uuid,gid uuid,eids uuid[])
RETURNS boolean LANGUAGE sql AS $$
    SELECT cardinality(eids)=(SELECT count(*) FROM goal_evidence e
      WHERE e.user_id=uid AND e.instance_id=iid AND e.goal_id=gid
        AND e.evidence_id=ANY(eids)
        AND dialogue_turn_current(e.user_id,e.instance_id,e.source_conversation_id,e.source_turn_id)
        AND goal_report_reference_current(uid,iid,gid,e.evidence_id))
$$;

CREATE OR REPLACE FUNCTION workflow_task_report_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (SELECT 1 FROM task_outcome_reports r
        WHERE r.report_id=rid AND r.user_id=uid AND r.instance_id=iid
          AND NOT workflow_retention_dependency(uid,iid,rid,NULL,'task_outcome')
          AND workflow_source_current(uid,iid,r.source_conversation_id,r.source_turn_id,r.approval_turn_id))
$$;

CREATE OR REPLACE FUNCTION workflow_task_confirmation_current(uid uuid,iid uuid,cid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (SELECT 1 FROM task_user_confirmations c
        JOIN task_outcome_reports r ON r.report_id=c.report_id AND r.task_id=c.task_id
          AND r.goal_id=c.goal_id AND r.user_id=c.user_id AND r.instance_id=c.instance_id
        WHERE c.confirmation_id=cid AND c.user_id=uid AND c.instance_id=iid
          AND NOT workflow_retention_dependency(uid,iid,cid,NULL,'task_confirmation')
          AND r.report='DONE'
          AND workflow_source_current(uid,iid,c.source_conversation_id,c.source_turn_id,c.approval_turn_id)
          AND workflow_source_current(uid,iid,r.source_conversation_id,r.source_turn_id,r.approval_turn_id))
$$;

CREATE OR REPLACE FUNCTION workflow_step_event_current(uid uuid,iid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_run_step_events e
        WHERE e.step_event_id=eid AND e.user_id=uid AND e.instance_id=iid
          AND NOT workflow_retention_dependency(uid,iid,eid,NULL,'run_step_event')
          AND workflow_source_current(uid,iid,e.source_conversation_id,e.source_turn_id,e.approval_turn_id)
          AND workflow_step_context_current(uid,iid,e.step_event_id)
          AND NOT EXISTS (
              SELECT 1 FROM procedure_run_step_events newer
              WHERE newer.run_id=e.run_id AND newer.step_id=e.step_id
                AND newer.user_id=uid AND newer.instance_id=iid
                AND newer.step_version>e.step_version AND newer.kind='CORRECTED')
          AND (CASE
              WHEN e.kind='USER_CONFIRMED' OR
                   (e.kind='INSTRUCTION_DELIVERED' AND e.new_status<>'INSTRUCTED')
              THEN COALESCE((
                  SELECT workflow_source_current(uid,iid,prior.source_conversation_id,
                                                 prior.source_turn_id,prior.approval_turn_id)
                         AND workflow_step_context_current(uid,iid,prior.step_event_id)
                         AND prior.new_status=CASE WHEN e.kind='USER_CONFIRMED'
                                             THEN 'USER_REPORTED_DONE' ELSE e.new_status END
                  FROM procedure_run_step_events prior
                  WHERE prior.run_id=e.run_id AND prior.step_id=e.step_id
                    AND prior.user_id=uid AND prior.instance_id=iid
                    AND prior.step_version<e.step_version AND prior.kind<>'INSTRUCTION_DELIVERED'
                  ORDER BY prior.step_version DESC LIMIT 1
              ),false)
              ELSE true END)
          AND NOT EXISTS (
              SELECT 1 FROM procedure_agent_operation_authorizations a
              WHERE a.result_event_id=e.event_id AND a.user_id=uid AND a.instance_id=iid
                AND NOT workflow_agent_grant_current(uid,iid,a.operation_id))
    )
$$;

CREATE OR REPLACE FUNCTION workflow_evaluation_current(uid uuid,iid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_run_evaluations e
        JOIN procedure_runs r ON r.run_id=e.run_id AND r.user_id=e.user_id AND r.instance_id=e.instance_id
        WHERE e.evaluation_id=eid AND e.user_id=uid AND e.instance_id=iid
          AND NOT workflow_retention_dependency(uid,iid,eid,NULL,'procedure_evaluation')
          AND workflow_source_current(uid,iid,e.source_conversation_id,e.source_turn_id,NULL)
          AND workflow_diagnostic_reference_current(uid,iid,e.evaluation_id)
          AND workflow_source_current(uid,iid,r.source_conversation_id,r.source_turn_id,r.approval_turn_id)
          -- A runtime decision is separate from step success evidence.
          -- A later revision cannot silently replace the path evaluated.
          AND (r.runtime_optional_step_id IS NULL OR (
              workflow_runtime_branch_state(uid,iid,r.run_id)<>'REASSESSMENT_REQUIRED'
              AND NOT EXISTS (
                  SELECT 1 FROM procedure_runtime_branch_decisions d
                  WHERE d.run_id=r.run_id AND d.user_id=uid AND d.instance_id=iid
                    AND d.run_version>e.run_version)))
          AND NOT EXISTS (
              SELECT 1 FROM procedure_run_evaluations later
              WHERE later.run_id=e.run_id AND later.user_id=uid AND later.instance_id=iid
                AND later.evaluation_revision>e.evaluation_revision)
          AND NOT EXISTS (
              SELECT 1 FROM procedure_evaluation_step_evidence s
              WHERE s.evaluation_id=e.evaluation_id AND s.user_id=uid AND s.instance_id=iid
                AND NOT workflow_step_event_current(uid,iid,s.step_event_id))
          AND NOT EXISTS (
              SELECT 1 FROM (
                  SELECT DISTINCT ON (s.step_id) s.step_event_id,s.new_status
                  FROM procedure_run_step_events s
                  WHERE s.run_id=e.run_id AND s.user_id=uid AND s.instance_id=iid
                    AND s.run_version<=e.run_version
                  ORDER BY s.step_id,s.step_version DESC
              ) heads WHERE heads.new_status NOT IN ('NOT_STARTED','NEEDS_REVIEW')
                AND NOT workflow_step_event_current(uid,iid,heads.step_event_id))
    )
$$;

CREATE OR REPLACE FUNCTION workflow_proposal_current(uid uuid,iid uuid,pid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (SELECT 1 FROM procedure_adaptation_proposals p
        WHERE p.proposal_id=pid AND p.user_id=uid AND p.instance_id=iid
          AND NOT workflow_retention_dependency(uid,iid,pid,NULL,'procedure_proposal')
          AND workflow_source_current(uid,iid,p.source_conversation_id,p.source_turn_id,NULL)
          AND workflow_evaluation_current(uid,iid,p.evaluation_id))
$$;

-- Source-only fences from 0152 still apply. These guard inherited
-- evidence and late pin inserts after an exclusion (same transaction).
CREATE FUNCTION fence_workflow_retention() RETURNS trigger LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    oid uuid;
    kind text;
BEGIN
    CASE TG_TABLE_NAME
        WHEN 'goal_evidence' THEN oid:=NEW.evidence_id; kind:='goal_evidence';
        WHEN 'goal_outcome_assessments' THEN oid:=NEW.assessment_id; kind:='goal_assessment';
        WHEN 'task_outcome_reports' THEN oid:=NEW.report_id; kind:='task_outcome';
        WHEN 'task_user_confirmations' THEN oid:=NEW.confirmation_id; kind:='task_confirmation';
        WHEN 'procedure_run_step_events' THEN oid:=NEW.step_event_id; kind:='run_step_event';
        WHEN 'procedure_run_evaluations' THEN oid:=NEW.evaluation_id; kind:='procedure_evaluation';
        WHEN 'procedure_adaptation_proposals' THEN oid:=NEW.proposal_id; kind:='procedure_proposal';
        WHEN 'goal_outcome_report_pins' THEN oid:=NEW.assessment_id; kind:='goal_assessment';
        WHEN 'procedure_evaluation_step_evidence' THEN oid:=NEW.evaluation_id; kind:='procedure_evaluation';
        ELSE RAISE EXCEPTION 'unknown workflow evidence boundary';
    END CASE;
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=NEW.user_id AND instance_id=NEW.instance_id FOR SHARE;
    IF NOT FOUND OR workflow_retention_dependency(NEW.user_id,NEW.instance_id,oid,NULL,kind) THEN
        RAISE EXCEPTION 'withdrawn owner source or excluded workflow evidence cannot create new evidence'
            USING ERRCODE='P7501';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER zz_workflow_retention_goal_evidence
    AFTER INSERT ON goal_evidence DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_goal_assessment
    AFTER INSERT ON goal_outcome_assessments DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_task_outcome
    AFTER INSERT ON task_outcome_reports DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_task_confirmation
    AFTER INSERT ON task_user_confirmations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_run_step_event
    AFTER INSERT ON procedure_run_step_events DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_procedure_evaluation
    AFTER INSERT ON procedure_run_evaluations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_procedure_proposal
    AFTER INSERT ON procedure_adaptation_proposals DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_goal_assessment_pin
    AFTER INSERT ON goal_outcome_report_pins DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_evaluation_pin
    AFTER INSERT ON procedure_evaluation_step_evidence DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
