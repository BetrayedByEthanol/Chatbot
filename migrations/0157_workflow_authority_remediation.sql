-- F7c3d17e: exact completion and approval-evidence reconciliation.
-- An exclusion withdraws eligibility, never the fact that work occurred.
-- Research/synthesis identities are immutable stages; all their attempts
-- inherit stage provenance. No per-attempt deletion or new execution grant.
ALTER TABLE memory_owner_remediation_receipts
    DROP CONSTRAINT remediation_outcome_v5,
    DROP CONSTRAINT remediation_owner_shape_v5,
    ADD CONSTRAINT remediation_outcome_v6 CHECK(outcome IN
        ('REAPPRAISED','CANCELLED','CANCEL_REQUESTED','EVIDENCE_REJECTED',
         'RESPONSE_EXCLUDED','SUMMARY_EXCLUDED','EPISODE_EXCLUDED',
         'THREAD_EXCLUDED','REFERENT_EXCLUDED','PENDING_ACT_EXCLUDED','TOOL_CALL_EXCLUDED','FOLLOWUP_EXCLUDED',
         'GOAL_EVIDENCE_EXCLUDED','GOAL_ASSESSMENT_EXCLUDED','TASK_OUTCOME_EXCLUDED','TASK_CONFIRMATION_EXCLUDED','STEP_EVENT_EXCLUDED','PROCEDURE_EVALUATION_EXCLUDED','PROCEDURE_PROPOSAL_EXCLUDED','RESEARCH_AUTHORIZATION_EXCLUDED','SYNTHESIS_AUTHORIZATION_EXCLUDED','AGENT_COMPLETION_EXCLUDED','RESEARCH_COMPLETION_EXCLUDED','AGENT_AUTHORIZATION_EXCLUDED','ADAPTATION_DECISION_EXCLUDED')),
    ADD CONSTRAINT remediation_owner_shape_v6 CHECK(
        (owner='RUNTIME' AND outcome IN ('CANCELLED','CANCEL_REQUESTED') AND owner_event_id IS NOT NULL)
        OR (owner IN ('EMOTION','RELATIONSHIP') AND outcome='REAPPRAISED' AND object_id=instance_id AND owner_event_id IS NULL)
        OR (owner='COGNITION' AND outcome='EVIDENCE_REJECTED' AND owner_event_id IS NULL)
        OR (owner='CONVERSATION' AND outcome IN ('RESPONSE_EXCLUDED','SUMMARY_EXCLUDED',
            'THREAD_EXCLUDED','REFERENT_EXCLUDED','PENDING_ACT_EXCLUDED','TOOL_CALL_EXCLUDED','FOLLOWUP_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='MEMORY' AND outcome='EPISODE_EXCLUDED'
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='GOAL' AND outcome IN ('GOAL_EVIDENCE_EXCLUDED','GOAL_ASSESSMENT_EXCLUDED','RESEARCH_AUTHORIZATION_EXCLUDED','SYNTHESIS_AUTHORIZATION_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='TASK' AND outcome IN ('TASK_OUTCOME_EXCLUDED','TASK_CONFIRMATION_EXCLUDED','AGENT_COMPLETION_EXCLUDED','RESEARCH_COMPLETION_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='PROCEDURE' AND outcome IN ('STEP_EVENT_EXCLUDED','PROCEDURE_EVALUATION_EXCLUDED','PROCEDURE_PROPOSAL_EXCLUDED','AGENT_AUTHORIZATION_EXCLUDED','ADAPTATION_DECISION_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL));

CREATE OR REPLACE FUNCTION workflow_exclusion_surface(effect text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE effect
        WHEN 'GOAL_EVIDENCE_EXCLUDED' THEN 'goal_evidence'
        WHEN 'GOAL_ASSESSMENT_EXCLUDED' THEN 'goal_assessment'
        WHEN 'TASK_OUTCOME_EXCLUDED' THEN 'task_outcome'
        WHEN 'TASK_CONFIRMATION_EXCLUDED' THEN 'task_confirmation'
        WHEN 'STEP_EVENT_EXCLUDED' THEN 'run_step_event'
        WHEN 'PROCEDURE_EVALUATION_EXCLUDED' THEN 'procedure_evaluation'
        WHEN 'PROCEDURE_PROPOSAL_EXCLUDED' THEN 'procedure_proposal'
        WHEN 'RESEARCH_AUTHORIZATION_EXCLUDED' THEN 'research_authorization'
        WHEN 'SYNTHESIS_AUTHORIZATION_EXCLUDED' THEN 'synthesis_authorization'
        WHEN 'AGENT_COMPLETION_EXCLUDED' THEN 'task_agent_completion'
        WHEN 'RESEARCH_COMPLETION_EXCLUDED' THEN 'task_research_completion'
        WHEN 'AGENT_AUTHORIZATION_EXCLUDED' THEN 'agent_authorization'
        WHEN 'ADAPTATION_DECISION_EXCLUDED' THEN 'adaptation_decision'
    END
$$;

-- Resolve the common completion identity to its actual owner relation.
-- Do not infer completion kind from a task's present status.
CREATE FUNCTION workflow_completion_surface(uid uuid,iid uuid,cid uuid)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN i.kind='USER_CONFIRMED' AND EXISTS(SELECT 1 FROM task_user_confirmations c
            WHERE c.user_id=uid AND c.instance_id=iid AND c.confirmation_id=cid AND c.task_id=i.task_id)
            THEN 'task_confirmation'
        WHEN i.kind='AGENT_VERIFIED' AND EXISTS(SELECT 1 FROM task_agent_completions c
            WHERE c.user_id=uid AND c.instance_id=iid AND c.completion_id=cid AND c.task_id=i.task_id)
            THEN 'task_agent_completion'
        WHEN i.kind='AGENT_VERIFIED' AND EXISTS(SELECT 1 FROM task_research_completions c
            WHERE c.user_id=uid AND c.instance_id=iid AND c.completion_id=cid AND c.task_id=i.task_id)
            THEN 'task_research_completion'
    END FROM task_completion_identities i
    WHERE i.user_id=uid AND i.instance_id=iid AND i.completion_id=cid
$$;

CREATE OR REPLACE FUNCTION workflow_retention_parents(uid uuid,iid uuid,oid uuid,surface_key text)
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
    UNION ALL
    -- Exact completion pin in an independent Goal assessment.
    SELECT workflow_completion_surface(uid,iid,c.completion_id),c.completion_id
      FROM goal_outcome_assessments a JOIN task_completion_identities c
        ON c.completion_id=a.completion_id AND c.task_id=a.task_id
        AND c.user_id=a.user_id AND c.instance_id=a.instance_id
      WHERE surface_key='goal_assessment' AND a.user_id=uid AND a.instance_id=iid AND a.assessment_id=oid
    UNION ALL
    -- Only credited occurrences in the immutable recurring snapshot.
    -- Ineligible occurrences are intentionally retained as historical metadata.
    SELECT 'task_outcome',r.report_id FROM goal_outcome_assessments a
      CROSS JOIN LATERAL jsonb_array_elements(CASE
          WHEN jsonb_typeof(a.recurring_metric->'occurrences')='array'
          THEN a.recurring_metric->'occurrences' ELSE '[]'::jsonb END) o(item)
      JOIN task_outcome_reports r ON r.user_id=a.user_id AND r.instance_id=a.instance_id
        AND r.task_id::text=item->>'task_id' AND r.report_id::text=item->>'report_id'
      WHERE surface_key='goal_assessment' AND a.user_id=uid AND a.instance_id=iid AND a.assessment_id=oid
        AND item->>'evidence_state' IN ('USER_REPORTED','USER_CONFIRMED')
    UNION ALL
    SELECT 'task_confirmation',c.confirmation_id FROM goal_outcome_assessments a
      CROSS JOIN LATERAL jsonb_array_elements(CASE
          WHEN jsonb_typeof(a.recurring_metric->'occurrences')='array'
          THEN a.recurring_metric->'occurrences' ELSE '[]'::jsonb END) o(item)
      JOIN task_user_confirmations c ON c.user_id=a.user_id AND c.instance_id=a.instance_id
        AND c.task_id::text=item->>'task_id' AND c.confirmation_id::text=item->>'confirmation_id'
        AND c.report_id::text=item->>'report_id'
      WHERE surface_key='goal_assessment' AND a.user_id=uid AND a.instance_id=iid AND a.assessment_id=oid
        AND item->>'evidence_state'='USER_CONFIRMED'
    UNION ALL
    SELECT workflow_completion_surface(uid,iid,p.prerequisite_confirmation_id),p.prerequisite_confirmation_id
      FROM task_confirmation_prerequisites p
      WHERE surface_key IN ('task_confirmation','task_agent_completion','task_research_completion')
        AND p.user_id=uid AND p.instance_id=iid AND p.confirmation_id=oid
    UNION ALL
    SELECT 'agent_authorization',c.operation_id FROM task_agent_completions c
      WHERE surface_key='task_agent_completion' AND c.user_id=uid AND c.instance_id=iid AND c.completion_id=oid
    UNION ALL
    SELECT 'run_step_event',c.step_event_id FROM task_agent_completions c
      WHERE surface_key='task_agent_completion' AND c.user_id=uid AND c.instance_id=iid AND c.completion_id=oid
    UNION ALL
    SELECT 'research_authorization',c.operation_id FROM task_research_completions c
      WHERE surface_key='task_research_completion' AND c.user_id=uid AND c.instance_id=iid AND c.completion_id=oid
    UNION ALL
    SELECT 'agent_authorization',a.operation_id FROM procedure_run_step_events e
      JOIN procedure_agent_operation_authorizations a ON a.result_event_id=e.event_id
        AND a.user_id=e.user_id AND a.instance_id=e.instance_id AND a.run_id=e.run_id AND a.step_id=e.step_id
      WHERE surface_key='run_step_event' AND e.user_id=uid AND e.instance_id=iid AND e.step_event_id=oid
    UNION ALL
    SELECT 'agent_authorization',l.source_operation_id FROM procedure_agent_resume_links l
      WHERE surface_key='agent_authorization' AND l.user_id=uid AND l.instance_id=iid AND l.operation_id=oid
    UNION ALL
    SELECT workflow_completion_surface(uid,iid,c.completion_id),c.completion_id
      FROM procedure_agent_operation_authorizations a
      CROSS JOIN LATERAL jsonb_each_text(CASE
          WHEN jsonb_typeof(a.task_prerequisite_confirmations)='object'
          THEN a.task_prerequisite_confirmations ELSE '{}'::jsonb END) p(task_key,completion_key)
      JOIN task_completion_identities c ON c.user_id=a.user_id AND c.instance_id=a.instance_id
        AND c.task_id::text=p.task_key AND c.completion_id::text=p.completion_key
      WHERE surface_key='agent_authorization' AND a.user_id=uid AND a.instance_id=iid AND a.operation_id=oid
    UNION ALL
    -- The stage pins a run version, not its later progress. A subsequently
    -- created step event is never retrospectively a dependency of approval.
    SELECT 'run_step_event',h.step_event_id FROM procedure_agent_operation_authorizations a
      CROSS JOIN LATERAL (
          SELECT DISTINCT ON (s.step_id) s.step_event_id,s.new_status
          FROM procedure_run_step_events s
          WHERE s.user_id=a.user_id AND s.instance_id=a.instance_id AND s.run_id=a.run_id
            AND s.run_version<=a.run_version
          ORDER BY s.step_id,s.step_version DESC
      ) h
      WHERE surface_key='agent_authorization' AND a.user_id=uid AND a.instance_id=iid AND a.operation_id=oid
        AND h.new_status NOT IN ('NOT_STARTED','NEEDS_REVIEW')
    UNION ALL
    SELECT 'task_plan_source',a.task_id FROM procedure_agent_operation_authorizations a
      WHERE surface_key='agent_authorization' AND a.user_id=uid AND a.instance_id=iid AND a.operation_id=oid
    UNION ALL
    SELECT 'run_source',a.run_id FROM procedure_agent_operation_authorizations a
      WHERE surface_key='agent_authorization' AND a.user_id=uid AND a.instance_id=iid AND a.operation_id=oid
    UNION ALL
    SELECT 'run_source',a.run_id FROM procedure_run_evaluations a
      WHERE surface_key='procedure_evaluation' AND a.user_id=uid AND a.instance_id=iid AND a.evaluation_id=oid
    UNION ALL
    SELECT 'task_plan_source',g.task_id FROM goal_research_task_grants g
      WHERE surface_key='research_authorization' AND g.user_id=uid AND g.instance_id=iid AND g.research_id=oid
    UNION ALL
    SELECT 'research_authorization',j.research_id FROM research_synthesis_jobs j
      WHERE surface_key='synthesis_authorization' AND j.user_id=uid AND j.instance_id=iid AND j.synthesis_id=oid
    UNION ALL
    -- A rejection is not promotion of the proposal. Fresh rejection or
    -- correction must remain possible when prior evidence was excluded.
    SELECT 'procedure_proposal',d.proposal_id FROM procedure_adaptation_decisions d
      WHERE surface_key='adaptation_decision' AND d.user_id=uid AND d.instance_id=iid
        AND d.proposal_id=oid AND d.decision='APPLY'
$$;

CREATE OR REPLACE FUNCTION workflow_retention_direct_withdrawn(uid uuid,iid uuid,oid uuid,mid uuid,kind text)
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
    WHEN 'research_authorization' THEN EXISTS(SELECT 1 FROM external_strategy_research a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.research_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'synthesis_authorization' THEN EXISTS(SELECT 1 FROM research_synthesis_jobs a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.synthesis_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'agent_authorization' THEN EXISTS(SELECT 1 FROM procedure_agent_operation_authorizations a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.operation_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'adaptation_decision' THEN EXISTS(SELECT 1 FROM procedure_adaptation_decisions a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.proposal_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'task_plan_source' THEN EXISTS(SELECT 1 FROM goal_tasks a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.task_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'run_source' THEN EXISTS(SELECT 1 FROM procedure_runs a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.run_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    ELSE false END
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
                          AND decision->'identity'->>'surface' IN ('goal_evidence','goal_assessment','research_authorization','synthesis_authorization')
                          AND decision->>'disposition'='EXCLUDE_FROM_RECALL_REQUIRED')=1
                  AND workflow_retention_dependency(NEW.user_id,NEW.instance_id,NEW.object_id,
                      r.memory_id,workflow_exclusion_surface(NEW.outcome)))
            WHEN 'TASK' THEN EXISTS(SELECT 1 FROM memory_cross_owner_reviews r
                WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id AND r.request_id=NEW.review_id
                  AND (SELECT count(*) FROM jsonb_array_elements(r.command_json->'decisions') d(decision)
                        WHERE decision->'identity'->>'object_id'=NEW.object_id::text
                          AND decision->'identity'->>'surface' IN ('task_outcome','task_confirmation','task_agent_completion','task_research_completion')
                          AND decision->>'disposition'='EXCLUDE_FROM_RECALL_REQUIRED')=1
                  AND workflow_retention_dependency(NEW.user_id,NEW.instance_id,NEW.object_id,
                      r.memory_id,workflow_exclusion_surface(NEW.outcome)))
            WHEN 'PROCEDURE' THEN EXISTS(SELECT 1 FROM memory_cross_owner_reviews r
                WHERE r.user_id=NEW.user_id AND r.instance_id=NEW.instance_id AND r.request_id=NEW.review_id
                  AND (SELECT count(*) FROM jsonb_array_elements(r.command_json->'decisions') d(decision)
                        WHERE decision->'identity'->>'object_id'=NEW.object_id::text
                          AND decision->'identity'->>'surface' IN ('run_step_event','procedure_evaluation','procedure_proposal','agent_authorization','adaptation_decision')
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

CREATE OR REPLACE FUNCTION workflow_agent_grant_current(uid uuid,iid uuid,oid uuid)
RETURNS boolean LANGUAGE sql AS $$
    WITH RECURSIVE chain(operation_id,depth) AS (
        SELECT oid,1
        UNION ALL
        SELECT l.source_operation_id,c.depth+1 FROM chain c
        JOIN procedure_agent_resume_links l ON l.operation_id=c.operation_id
          AND l.user_id=uid AND l.instance_id=iid
        WHERE c.depth<32
    )
    SELECT NOT workflow_retention_dependency(uid,iid,oid,NULL,'agent_authorization') AND COALESCE(bool_and(
        EXISTS (SELECT 1 FROM procedure_agent_operation_authorizations a
            WHERE a.operation_id=c.operation_id AND a.user_id=uid AND a.instance_id=iid
              AND workflow_source_current(uid,iid,a.source_conversation_id,a.source_turn_id,a.approval_turn_id))
        AND NOT (c.depth=32 AND EXISTS (
            SELECT 1 FROM procedure_agent_resume_links l WHERE l.operation_id=c.operation_id
              AND l.user_id=uid AND l.instance_id=iid))
    ),false) FROM chain c
$$;

CREATE OR REPLACE FUNCTION workflow_agent_task_completion_current(uid uuid,iid uuid,cid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM task_agent_completions c
        JOIN goal_tasks t ON t.task_id=c.task_id AND t.goal_id=c.goal_id
          AND t.user_id=c.user_id AND t.instance_id=c.instance_id
        JOIN operations o ON o.operation_id=c.operation_id AND o.task_id=c.task_id
          AND o.user_id=c.user_id AND o.instance_id=c.instance_id
        JOIN procedure_agent_operation_authorizations a ON a.operation_id=c.operation_id
          AND a.user_id=c.user_id AND a.instance_id=c.instance_id AND a.task_id=c.task_id
          AND a.run_id=c.run_id AND a.step_id=c.step_id
        JOIN procedure_runs r ON r.run_id=c.run_id AND r.task_id=c.task_id
          AND r.user_id=c.user_id AND r.instance_id=c.instance_id
        JOIN procedure_run_steps s ON s.run_id=c.run_id AND s.step_id=c.step_id
          AND s.user_id=c.user_id AND s.instance_id=c.instance_id
        JOIN procedure_run_step_events se ON se.step_event_id=c.step_event_id
          AND se.run_id=c.run_id AND se.step_id=c.step_id AND se.user_id=c.user_id
          AND se.instance_id=c.instance_id
        JOIN events e ON e.event_id=se.event_id AND e.user_id=c.user_id AND e.instance_id=c.instance_id
        JOIN procedure_agent_operation_results result ON result.operation_id=c.operation_id
          AND result.claim_generation=c.claim_generation
        JOIN events accepted ON accepted.event_id=c.event_id AND accepted.user_id=c.user_id
          AND accepted.instance_id=c.instance_id
        WHERE c.completion_id=cid AND c.user_id=uid AND c.instance_id=iid
          AND NOT workflow_retention_dependency(uid,iid,cid,NULL,'task_agent_completion')
          AND t.status='AGENT_VERIFIED' AND t.version=c.task_version
          AND t.executor='AGENT' AND t.evidence_policy='OPERATION_RESULT'
          AND t.capability='text.statistics.v1'
          AND o.status='COMPLETED' AND o.effect_status='CONFIRMED' AND o.effect_class='READ_ONLY'
          AND o.operation_type='procedure.agent.text.statistics.v1'
          AND o.version=c.operation_version AND o.claim_generation=c.claim_generation
          AND o.result_ref='procedure-result:'||c.operation_id::text||':'||c.claim_generation::text
          AND a.state='RECONCILED' AND a.capability=t.capability
          AND a.task_version=c.task_version-1 AND a.selection_generation=o.selection_generation
          AND o.input_versions=jsonb_build_object('task',a.task_version,
                'procedure_run',a.run_version,'procedure_step',a.step_version)
          AND a.result_event_id=se.event_id
          AND r.status IN ('ACTIVE','PAUSED','USER_CONFIRMED') AND r.version>=c.run_version
          AND s.executor='AGENT' AND s.capability=t.capability AND s.status='VERIFIED'
          AND s.version=c.step_version AND s.version=a.step_version+1
          AND s.last_step_event_id=c.step_event_id
          AND se.kind='VERIFIED' AND se.new_status='VERIFIED'
          AND se.step_version=c.step_version AND se.run_version=a.run_version+1
          AND c.run_version>=se.run_version
          AND e.event_type='procedure.agent.result_accepted.v1' AND e.trust_level='TRUSTED_PLATFORM'
          AND e.payload->>'operation_id'=c.operation_id::text
          AND e.payload->>'run_id'=c.run_id::text AND e.payload->>'step_id'=c.step_id
          AND e.payload->>'step_event_id'=c.step_event_id::text
          AND e.payload->>'claim_generation'=c.claim_generation::text
          AND e.payload->>'result_ref'=o.result_ref AND e.payload->>'status'='VERIFIED'
          AND accepted.event_type='goal.task.agent_verified.v1'
          AND accepted.trust_level='TRUSTED_PLATFORM'
          AND accepted.payload->>'completion_id'=c.completion_id::text
          AND accepted.payload->>'task_id'=c.task_id::text
          AND t.completion_criterion='Return exact text.statistics.v1 output with max_words='||
                a.max_words::text||' for the following input:'||chr(10)||s.instruction
          AND c.criterion_sha256=encode(sha256(convert_to(t.completion_criterion,'UTF8')),'hex')
          AND c.result_sha256=encode(sha256(convert_to(result.result_text,'UTF8')),'hex')
          AND workflow_task_plan_current(uid,iid,c.task_id)
          AND workflow_agent_grant_current(uid,iid,c.operation_id)
          AND workflow_run_current(uid,iid,c.run_id)
          AND workflow_step_event_current(uid,iid,c.step_event_id)
          AND NOT EXISTS (SELECT 1 FROM task_agent_completion_reopenings x
                          WHERE x.completion_id=c.completion_id)
    ) OR workflow_research_task_completion_current(uid,iid,cid)
$$;

CREATE OR REPLACE FUNCTION research_task_completion_binding_current(uid uuid,iid uuid,cid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM task_research_completions c
        JOIN task_completion_identities identity ON identity.completion_id=c.completion_id
          AND identity.task_id=c.task_id AND identity.user_id=c.user_id AND identity.instance_id=c.instance_id
        JOIN goal_tasks t ON t.task_id=c.task_id AND t.goal_id=c.goal_id
          AND t.user_id=c.user_id AND t.instance_id=c.instance_id
        JOIN goal_research_task_grants g ON g.research_id=c.operation_id AND g.task_id=c.task_id
          AND g.goal_id=c.goal_id AND g.user_id=c.user_id AND g.instance_id=c.instance_id
        JOIN external_strategy_research j ON j.research_id=g.research_id AND j.goal_id=g.goal_id
          AND j.user_id=g.user_id AND j.instance_id=g.instance_id
        JOIN operations o ON o.operation_id=c.operation_id AND o.task_id=c.task_id
          AND o.user_id=c.user_id AND o.instance_id=c.instance_id
        JOIN external_strategy_research_results r ON r.research_id=c.operation_id
          AND r.claim_generation=c.claim_generation AND r.user_id=c.user_id AND r.instance_id=c.instance_id
        JOIN events e ON e.event_id=c.event_id AND e.user_id=c.user_id AND e.instance_id=c.instance_id
        WHERE c.completion_id=cid AND c.user_id=uid AND c.instance_id=iid
          AND NOT workflow_retention_dependency(uid,iid,cid,NULL,'task_research_completion')
          AND identity.kind='AGENT_VERIFIED' AND identity.task_version=c.task_version
          AND t.status='AGENT_VERIFIED' AND t.version=c.task_version AND NOT t.suspended
          AND t.executor='AGENT' AND t.evidence_policy='OPERATION_RESULT'
          AND t.capability='research.crossref.v1'
          AND t.title='Discover external strategy references'
          AND t.action_description='Discover Crossref bibliographic references for: '||j.query
          AND t.completion_criterion='Retrieve at least one current Crossref bibliographic reference for the approved query.'
          AND t.evidence_requirement='Exact completed research attempt with current source and approval; metadata only.'
          AND g.task_version=c.task_version-1
          AND o.status='COMPLETED' AND o.effect_status='CONFIRMED' AND o.effect_class='READ_ONLY'
          AND o.operation_type='research.crossref.v1' AND o.origin='USER' AND o.priority_class='P1'
          AND o.execution_policy='FOREGROUND_ASYNC' AND o.version=c.operation_version
          AND o.claim_generation=c.claim_generation AND o.selection_generation=c.selection_generation
          AND j.selection_generation=c.selection_generation
          AND o.input_versions=jsonb_build_object('task',g.task_version)
          AND o.result_ref='external-research:'||c.operation_id::text||':'||c.claim_generation::text
          AND c.criterion_sha256=encode(sha256(convert_to(t.completion_criterion,'UTF8')),'hex')
          AND c.query_sha256=encode(sha256(convert_to(j.query,'UTF8')),'hex')
          AND c.result_sha256=r.content_sha256 AND c.reference_count=jsonb_array_length(r.payload::jsonb)
          AND e.event_type='goal.task.agent_verified.v1' AND e.trust_level='TRUSTED_PLATFORM'
          AND e.payload->>'criterion_kind'='CROSSREF_REFERENCES_V1'
          AND e.payload->>'completion_id'=c.completion_id::text AND e.payload->>'task_id'=c.task_id::text
          AND e.payload->>'operation_id'=c.operation_id::text AND e.payload->>'task_version'=c.task_version::text
          AND e.payload->>'claim_generation'=c.claim_generation::text
          AND e.payload->>'criterion_sha256'=c.criterion_sha256 AND e.payload->>'result_sha256'=c.result_sha256
          AND e.payload->>'query_sha256'=c.query_sha256 AND e.payload->>'reference_count'=c.reference_count::text
          AND NOT EXISTS(SELECT 1 FROM task_agent_completion_reopenings x WHERE x.completion_id=c.completion_id)
    )
$$;

CREATE OR REPLACE FUNCTION external_research_result_current(uid uuid,iid uuid,rid uuid,gen bigint)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM external_strategy_research j
        JOIN external_strategy_research_results r ON r.research_id=j.research_id
            AND r.user_id=j.user_id AND r.instance_id=j.instance_id
        JOIN operations o ON o.operation_id=j.research_id AND o.user_id=j.user_id
            AND o.instance_id=j.instance_id
        JOIN events e ON e.event_id=j.event_id AND e.user_id=j.user_id AND e.instance_id=j.instance_id
        WHERE j.user_id=uid AND j.instance_id=iid AND j.research_id=rid
          AND NOT workflow_retention_dependency(uid,iid,rid,NULL,'research_authorization')
          AND r.claim_generation=gen AND r.expires_at>clock_timestamp()
          AND r.content_sha256=encode(sha256(convert_to(r.payload,'UTF8')),'hex')
          AND o.status='COMPLETED' AND o.operation_type='research.crossref.v1'
          AND o.claim_generation=gen AND o.selection_generation=j.selection_generation
          AND o.result_ref='external-research:'||rid::text||':'||gen::text
          AND e.event_type='goal.external_research.staged.v1'
          AND e.trust_level='AUTHENTICATED_USER'
          AND e.payload->>'research_id'=rid::text AND e.payload->>'goal_id'=j.goal_id::text
          AND e.payload->>'goal_version'=j.goal_version::text AND e.payload->>'provider'=j.provider
          AND e.payload->>'query_sha256'=encode(sha256(convert_to(j.query,'UTF8')),'hex')
          AND e.payload->>'source_turn_id'=j.source_turn_id::text
          AND e.payload->>'approval_turn_id'=j.approval_turn_id::text
          AND workflow_source_current(uid,iid,j.source_conversation_id,j.source_turn_id,j.approval_turn_id)
          AND goal_research_task_result_current(uid,iid,rid)
    )
$$;

CREATE OR REPLACE FUNCTION research_synthesis_input_current(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM research_synthesis_jobs j
        JOIN external_strategy_research_results r ON r.research_id=j.research_id
            AND r.claim_generation=j.reference_generation AND r.user_id=j.user_id
            AND r.instance_id=j.instance_id
        JOIN external_strategy_research parent ON parent.research_id=j.research_id
            AND parent.user_id=j.user_id AND parent.instance_id=j.instance_id
        JOIN events e ON e.event_id=j.event_id AND e.user_id=j.user_id AND e.instance_id=j.instance_id
        WHERE j.user_id=uid AND j.instance_id=iid AND j.synthesis_id=sid
          AND NOT workflow_retention_dependency(uid,iid,sid,NULL,'synthesis_authorization')
          AND j.goal_version=parent.goal_version
          AND j.input_sha256=encode(sha256(convert_to(j.input_payload,'UTF8')),'hex')
          AND j.reference_sha256=r.content_sha256
          AND (r.payload::jsonb->(j.reference_ordinal-1)->>'doi')=j.doi
          AND external_research_result_current(uid,iid,j.research_id,j.reference_generation)
          AND e.event_type='goal.research_synthesis.staged.v1'
          AND e.trust_level='AUTHENTICATED_USER'
          AND e.payload->>'synthesis_id'=sid::text AND e.payload->>'goal_id'=j.goal_id::text
          AND e.payload->>'goal_version'=j.goal_version::text
          AND e.payload->>'input_sha256'=j.input_sha256
          AND e.payload->>'doi'=j.doi
          AND e.payload->'reference'->>'research_id'=j.research_id::text
          AND e.payload->'reference'->>'claim_generation'=j.reference_generation::text
          AND e.payload->'reference'->>'ordinal'=j.reference_ordinal::text
          AND e.payload->'reference'->>'content_sha256'=j.reference_sha256
          AND e.payload->>'source_turn_id'=j.source_turn_id::text
          AND e.payload->>'approval_turn_id'=j.approval_turn_id::text
          AND workflow_source_current(uid,iid,j.source_conversation_id,j.source_turn_id,j.approval_turn_id)
    )
$$;

CREATE OR REPLACE FUNCTION workflow_variant_current(uid uuid,iid uuid,vid uuid,rev integer)
RETURNS boolean LANGUAGE sql AS $$
    WITH RECURSIVE chain(revision,depth) AS (
        SELECT rev,1
        UNION ALL
        SELECT p.expected_revision,c.depth+1 FROM chain c
        JOIN procedure_adaptation_decisions d ON d.variant_id=vid
          AND d.user_id=uid AND d.instance_id=iid AND d.applied_revision=c.revision
          AND d.decision='APPLY'
        JOIN procedure_adaptation_proposals p ON p.proposal_id=d.proposal_id
          AND p.variant_id=d.variant_id AND p.user_id=d.user_id AND p.instance_id=d.instance_id
        WHERE c.depth<32 AND p.expected_revision<c.revision
    )
    SELECT count(*)<=32 AND EXISTS (
        SELECT 1 FROM personalized_procedures v
        WHERE v.variant_id=vid AND v.user_id=uid AND v.instance_id=iid
          AND (v.strategy_id IS NULL OR strategy_research_usable(uid,iid,v.strategy_id))
    ) AND COALESCE(bool_and(
        EXISTS (SELECT 1 FROM personalized_procedure_revisions v
            WHERE v.variant_id=vid AND v.user_id=uid AND v.instance_id=iid
              AND v.revision=c.revision
              AND workflow_source_current(uid,iid,v.source_conversation_id,v.source_turn_id,v.approval_turn_id))
        AND NOT EXISTS (
            SELECT 1 FROM procedure_adaptation_decisions d
            JOIN procedure_adaptation_proposals p ON p.proposal_id=d.proposal_id
              AND p.variant_id=d.variant_id AND p.user_id=d.user_id AND p.instance_id=d.instance_id
            WHERE d.variant_id=vid AND d.user_id=uid AND d.instance_id=iid
              AND d.decision='APPLY' AND d.applied_revision=c.revision
              AND (workflow_retention_dependency(uid,iid,d.proposal_id,NULL,'adaptation_decision')
                   OR NOT workflow_source_current(uid,iid,d.source_conversation_id,d.source_turn_id,d.approval_turn_id)
                   OR NOT workflow_proposal_current(uid,iid,p.proposal_id)
                   OR NOT EXISTS (SELECT 1 FROM chain prior
                        WHERE prior.depth=c.depth+1 AND prior.revision=p.expected_revision)))
    ),false) FROM chain c
$$;

CREATE OR REPLACE FUNCTION fence_workflow_retention() RETURNS trigger LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    oid uuid;
    kind text;
    uid uuid;
    iid uuid;
BEGIN
    IF TG_TABLE_NAME='procedure_agent_operation_results' THEN
        SELECT a.user_id,a.instance_id INTO uid,iid FROM procedure_agent_operation_authorizations a
            WHERE a.operation_id=NEW.operation_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'procedure result source lineage unavailable at commit'; END IF;
    ELSE
        uid:=NEW.user_id; iid:=NEW.instance_id;
    END IF;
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
        WHEN 'external_strategy_research' THEN oid:=NEW.research_id; kind:='research_authorization';
        WHEN 'research_synthesis_jobs' THEN oid:=NEW.synthesis_id; kind:='synthesis_authorization';
        WHEN 'task_agent_completions' THEN oid:=NEW.completion_id; kind:='task_agent_completion';
        WHEN 'task_research_completions' THEN oid:=NEW.completion_id; kind:='task_research_completion';
        WHEN 'procedure_agent_operation_authorizations' THEN oid:=NEW.operation_id; kind:='agent_authorization';
        WHEN 'procedure_adaptation_decisions' THEN oid:=NEW.proposal_id; kind:='adaptation_decision';
        WHEN 'task_confirmation_prerequisites' THEN
            oid:=NEW.confirmation_id; kind:=workflow_completion_surface(uid,iid,oid);
        WHEN 'procedure_agent_resume_links' THEN oid:=NEW.operation_id; kind:='agent_authorization';
        WHEN 'procedure_agent_operation_results' THEN oid:=NEW.operation_id; kind:='agent_authorization';
        WHEN 'goal_research_task_grants' THEN oid:=NEW.research_id; kind:='research_authorization';
        WHEN 'external_strategy_research_results' THEN oid:=NEW.research_id; kind:='research_authorization';
        WHEN 'research_synthesis_results' THEN oid:=NEW.synthesis_id; kind:='synthesis_authorization';
        WHEN 'goal_strategy_external_sources' THEN oid:=NEW.research_id; kind:='research_authorization';
        WHEN 'goal_strategy_synthesis_links' THEN oid:=NEW.synthesis_id; kind:='synthesis_authorization';
        ELSE RAISE EXCEPTION 'unknown workflow evidence boundary';
    END CASE;
    PERFORM 1 FROM historical_recall_revisions
        WHERE user_id=uid AND instance_id=iid FOR SHARE;
    IF NOT FOUND OR kind IS NULL OR workflow_retention_dependency(uid,iid,oid,NULL,kind) THEN
        RAISE EXCEPTION 'withdrawn owner source or excluded workflow evidence cannot create new evidence'
            USING ERRCODE='P7501';
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER zz_workflow_retention_research_authorization
    AFTER INSERT ON external_strategy_research DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_synthesis_authorization
    AFTER INSERT ON research_synthesis_jobs DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_task_agent_completion
    AFTER INSERT ON task_agent_completions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_task_research_completion
    AFTER INSERT ON task_research_completions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_agent_authorization
    AFTER INSERT ON procedure_agent_operation_authorizations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_adaptation_decision
    AFTER INSERT ON procedure_adaptation_decisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_completion_pin
    AFTER INSERT ON task_confirmation_prerequisites DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_resume_link
    AFTER INSERT ON procedure_agent_resume_links DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_agent_result
    AFTER INSERT ON procedure_agent_operation_results DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_research_task_grant
    AFTER INSERT ON goal_research_task_grants DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_research_result
    AFTER INSERT ON external_strategy_research_results DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_synthesis_result
    AFTER INSERT ON research_synthesis_results DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_research_strategy_pin
    AFTER INSERT ON goal_strategy_external_sources DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_synthesis_strategy_pin
    AFTER INSERT ON goal_strategy_synthesis_links DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
