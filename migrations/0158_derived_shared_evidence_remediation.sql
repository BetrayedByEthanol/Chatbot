-- F7c3d17f: exact derived reviews and publisher-scoped shared provenance.
-- Retain historical review decisions, plan versions and consumer records.
ALTER TABLE memory_owner_remediation_receipts
    DROP CONSTRAINT remediation_outcome_v6,
    DROP CONSTRAINT remediation_owner_shape_v6,
    ADD CONSTRAINT remediation_outcome_v7 CHECK(outcome IN
        ('REAPPRAISED','CANCELLED','CANCEL_REQUESTED','EVIDENCE_REJECTED',
         'RESPONSE_EXCLUDED','SUMMARY_EXCLUDED','EPISODE_EXCLUDED',
         'THREAD_EXCLUDED','REFERENT_EXCLUDED','PENDING_ACT_EXCLUDED','TOOL_CALL_EXCLUDED','FOLLOWUP_EXCLUDED',
         'GOAL_EVIDENCE_EXCLUDED','GOAL_ASSESSMENT_EXCLUDED','TASK_OUTCOME_EXCLUDED','TASK_CONFIRMATION_EXCLUDED','STEP_EVENT_EXCLUDED','PROCEDURE_EVALUATION_EXCLUDED','PROCEDURE_PROPOSAL_EXCLUDED','RESEARCH_AUTHORIZATION_EXCLUDED','SYNTHESIS_AUTHORIZATION_EXCLUDED','AGENT_COMPLETION_EXCLUDED','RESEARCH_COMPLETION_EXCLUDED','AGENT_AUTHORIZATION_EXCLUDED','ADAPTATION_DECISION_EXCLUDED','STRATEGY_EFFECTIVENESS_EXCLUDED','GOAL_LEARNING_EXCLUDED','GOAL_CONTRIBUTION_EXCLUDED','GOAL_PLAN_EXCLUDED','RESEARCH_SUITABILITY_EXCLUDED','PROCEDURE_CONTRIBUTION_EXCLUDED','RUNTIME_BRANCH_EXCLUDED','TEMPLATE_PUBLICATION_EXCLUDED')),
    ADD CONSTRAINT remediation_owner_shape_v7 CHECK(
        (owner='RUNTIME' AND outcome IN ('CANCELLED','CANCEL_REQUESTED') AND owner_event_id IS NOT NULL)
        OR (owner IN ('EMOTION','RELATIONSHIP') AND outcome='REAPPRAISED' AND object_id=instance_id AND owner_event_id IS NULL)
        OR (owner='COGNITION' AND outcome='EVIDENCE_REJECTED' AND owner_event_id IS NULL)
        OR (owner='CONVERSATION' AND outcome IN ('RESPONSE_EXCLUDED','SUMMARY_EXCLUDED',
            'THREAD_EXCLUDED','REFERENT_EXCLUDED','PENDING_ACT_EXCLUDED','TOOL_CALL_EXCLUDED','FOLLOWUP_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='MEMORY' AND outcome='EPISODE_EXCLUDED'
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='GOAL' AND outcome IN ('GOAL_EVIDENCE_EXCLUDED','GOAL_ASSESSMENT_EXCLUDED','RESEARCH_AUTHORIZATION_EXCLUDED','SYNTHESIS_AUTHORIZATION_EXCLUDED','STRATEGY_EFFECTIVENESS_EXCLUDED','GOAL_LEARNING_EXCLUDED','GOAL_CONTRIBUTION_EXCLUDED','GOAL_PLAN_EXCLUDED','RESEARCH_SUITABILITY_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='TASK' AND outcome IN ('TASK_OUTCOME_EXCLUDED','TASK_CONFIRMATION_EXCLUDED','AGENT_COMPLETION_EXCLUDED','RESEARCH_COMPLETION_EXCLUDED')
            AND previous_version=0 AND final_version=1 AND owner_event_id IS NULL)
        OR (owner='PROCEDURE' AND outcome IN ('STEP_EVENT_EXCLUDED','PROCEDURE_EVALUATION_EXCLUDED','PROCEDURE_PROPOSAL_EXCLUDED','AGENT_AUTHORIZATION_EXCLUDED','ADAPTATION_DECISION_EXCLUDED','PROCEDURE_CONTRIBUTION_EXCLUDED','RUNTIME_BRANCH_EXCLUDED','TEMPLATE_PUBLICATION_EXCLUDED')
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
        WHEN 'STRATEGY_EFFECTIVENESS_EXCLUDED' THEN 'strategy_effectiveness'
        WHEN 'GOAL_LEARNING_EXCLUDED' THEN 'goal_learning'
        WHEN 'GOAL_CONTRIBUTION_EXCLUDED' THEN 'goal_contribution'
        WHEN 'GOAL_PLAN_EXCLUDED' THEN 'goal_plan'
        WHEN 'RESEARCH_SUITABILITY_EXCLUDED' THEN 'research_suitability'
        WHEN 'PROCEDURE_CONTRIBUTION_EXCLUDED' THEN 'procedure_contribution'
        WHEN 'RUNTIME_BRANCH_EXCLUDED' THEN 'runtime_branch'
        WHEN 'TEMPLATE_PUBLICATION_EXCLUDED' THEN 'template_publication'
    END
$$;

CREATE FUNCTION workflow_template_publications(tid uuid,ver integer)
RETURNS TABLE(publication_user_id uuid,publication_instance_id uuid,publication_id uuid)
LANGUAGE sql STABLE AS $$
    SELECT v.source_user_id,v.source_instance_id,v.published_event_id
      FROM procedure_template_versions v WHERE v.template_id=tid AND v.version=ver
    UNION
    SELECT c.source_user_id,c.source_instance_id,c.published_event_id
      FROM procedure_template_versions v
      CROSS JOIN LATERAL jsonb_array_elements(CASE
          WHEN jsonb_typeof(v.definition->'components')='array'
          THEN v.definition->'components' ELSE '[]'::jsonb END) p(item)
      JOIN procedure_template_versions c ON c.template_id::text=item->>'template_id'
        AND c.version::text=item->>'template_version' AND c.persona_id=v.persona_id
      WHERE v.template_id=tid AND v.version=ver
$$;

CREATE FUNCTION workflow_template_version_current(tid uuid,ver integer)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_template_versions v
        JOIN procedure_templates t ON t.template_id=v.template_id AND t.persona_id=v.persona_id
        WHERE v.template_id=tid AND v.version=ver AND t.approved
          AND workflow_source_current(v.source_user_id,v.source_instance_id,
              v.source_conversation_id,v.source_turn_id,v.approval_turn_id)
          AND NOT workflow_retention_excluded(v.source_user_id,v.source_instance_id,
              v.published_event_id,'template_publication')
    )
$$;

CREATE FUNCTION workflow_shared_template_current(tid uuid,ver integer)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT workflow_template_version_current(tid,ver) AND EXISTS (
        SELECT 1 FROM procedure_template_versions v
        WHERE v.template_id=tid AND v.version=ver
          AND (NOT (v.definition ? 'components') OR jsonb_typeof(v.definition->'components')='array')
          AND NOT EXISTS (
              SELECT 1 FROM jsonb_array_elements(CASE
                  WHEN jsonb_typeof(v.definition->'components')='array'
                  THEN v.definition->'components' ELSE '[]'::jsonb END) p(item)
              LEFT JOIN procedure_template_versions c ON c.template_id::text=item->>'template_id'
                AND c.version::text=item->>'template_version' AND c.persona_id=v.persona_id
              WHERE c.template_id IS NULL OR c.template_id=v.template_id
                OR (c.definition ? 'components' AND c.definition->'components'<>'[]'::jsonb)
                OR NOT workflow_template_version_current(c.template_id,c.version))
    )
$$;

-- Cross-scope locks are late, sorted and NOWAIT; do not wait while holding
-- a different owner's locks. Recheck after acquiring the publisher fences.
CREATE FUNCTION lock_shared_template_evidence(tid uuid,ver integer)
RETURNS boolean LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    pin record;
BEGIN
    FOR pin IN SELECT DISTINCT publication_user_id,publication_instance_id
        FROM workflow_template_publications(tid,ver)
        ORDER BY publication_user_id,publication_instance_id
    LOOP
        PERFORM 1 FROM historical_recall_revisions h
            WHERE h.user_id=pin.publication_user_id AND h.instance_id=pin.publication_instance_id
            FOR SHARE NOWAIT;
        IF NOT FOUND THEN RETURN false; END IF;
    END LOOP;
    RETURN workflow_shared_template_current(tid,ver);
EXCEPTION WHEN lock_not_available THEN
    RETURN false;
END $$;

CREATE FUNCTION lock_shared_run_evidence(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    pin record;
BEGIN
    SELECT template_id,template_version INTO pin FROM procedure_runs
        WHERE user_id=uid AND instance_id=iid AND run_id=rid;
    IF NOT FOUND THEN RETURN false; END IF;
    RETURN lock_shared_template_evidence(pin.template_id,pin.template_version);
END $$;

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
    UNION ALL
    SELECT 'goal_assessment',a.outcome_assessment_id FROM goal_strategy_effectiveness_reviews a
      WHERE surface_key='strategy_effectiveness' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
    UNION ALL
    SELECT 'strategy_selection_source',a.selection_id FROM goal_strategy_effectiveness_reviews a
      WHERE surface_key='strategy_effectiveness' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
    UNION ALL
    SELECT 'strategy_selection_source',a.selection_id FROM goal_learning_reviews a
      WHERE surface_key='goal_learning' AND a.user_id=uid AND a.instance_id=iid AND a.learning_id=oid AND a.decision='ACCEPT'
    UNION ALL
    SELECT 'strategy_source',a.strategy_id FROM goal_research_suitability_reviews a
      WHERE surface_key='research_suitability' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid AND a.decision='CONSIDER'
    UNION ALL
    SELECT 'strategy_source',a.strategy_id FROM goal_strategy_selections a
      WHERE surface_key='strategy_selection_source' AND a.user_id=uid AND a.instance_id=iid AND a.selection_id=oid
    UNION ALL
    SELECT 'research_authorization',a.research_id FROM goal_strategy_external_sources a
      WHERE surface_key='strategy_source' AND a.user_id=uid AND a.instance_id=iid AND a.strategy_id=oid
    UNION ALL
    SELECT 'synthesis_authorization',a.synthesis_id FROM goal_strategy_synthesis_links a
      WHERE surface_key='strategy_source' AND a.user_id=uid AND a.instance_id=iid AND a.strategy_id=oid
    UNION ALL
    SELECT 'strategy_selection_source',a.selection_id FROM procedure_contribution_reviews a
      WHERE surface_key='procedure_contribution' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid AND a.decision='ACCEPT'
    UNION ALL
    SELECT 'strategy_effectiveness',g.review_id FROM goal_learning_reviews a
      CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a.snapshot::jsonb->'strategy_reviews')='array'
          THEN a.snapshot::jsonb->'strategy_reviews' ELSE '[]'::jsonb END) p(item)
      JOIN goal_strategy_effectiveness_reviews g ON g.review_id::text=item->>'review_id'
        AND g.user_id=a.user_id AND g.instance_id=a.instance_id AND g.goal_id=a.goal_id AND g.selection_id=a.selection_id
      WHERE surface_key='goal_learning' AND a.user_id=uid AND a.instance_id=iid AND a.learning_id=oid
        AND a.decision='ACCEPT' AND item->>'state'='CURRENT'
    UNION ALL
    SELECT 'goal_assessment',g.assessment_id FROM goal_learning_reviews a
      CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a.snapshot::jsonb->'outcome_observations')='array'
          THEN a.snapshot::jsonb->'outcome_observations' ELSE '[]'::jsonb END) p(item)
      JOIN goal_outcome_assessments g ON g.assessment_id::text=item->>'assessment_id'
        AND g.user_id=a.user_id AND g.instance_id=a.instance_id AND g.goal_id=a.goal_id
      WHERE surface_key='goal_learning' AND a.user_id=uid AND a.instance_id=iid AND a.learning_id=oid
        AND a.decision='ACCEPT' AND item->>'state'='CURRENT'
    UNION ALL
    SELECT 'procedure_evaluation',g.evaluation_id FROM goal_learning_reviews a
      CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a.snapshot::jsonb->'procedure_observations')='array'
          THEN a.snapshot::jsonb->'procedure_observations' ELSE '[]'::jsonb END) p(item)
      JOIN procedure_run_evaluations g ON g.evaluation_id::text=item->>'evaluation_id'
        AND g.user_id=a.user_id AND g.instance_id=a.instance_id AND g.run_id::text=item->>'run_id'
      WHERE surface_key='goal_learning' AND a.user_id=uid AND a.instance_id=iid AND a.learning_id=oid
        AND a.decision='ACCEPT' AND item->>'state'='CURRENT'
    UNION ALL
    SELECT 'goal_evidence',g.evidence_id FROM goal_plan_reviews a
      CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a.snapshot::jsonb->'branches')='array'
          THEN a.snapshot::jsonb->'branches' ELSE '[]'::jsonb END) p(item)
      JOIN goal_evidence g ON g.evidence_id::text=item->>'latest_report_id'
        AND g.user_id=a.user_id AND g.instance_id=a.instance_id AND g.goal_id::text=item->>'goal_id'
      WHERE surface_key='goal_plan' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
        AND item->>'report_state'='CURRENT'
    UNION ALL
    SELECT 'goal_contribution',g.review_id FROM goal_plan_reviews a
      CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a.snapshot::jsonb->'branches')='array'
          THEN a.snapshot::jsonb->'branches' ELSE '[]'::jsonb END) p(item)
      JOIN goal_contribution_reviews g ON g.review_id::text=item->>'contribution_review_id'
        AND g.user_id=a.user_id AND g.instance_id=a.instance_id AND g.parent_goal_id=a.goal_id AND g.child_goal_id::text=item->>'goal_id'
      WHERE surface_key='goal_plan' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
        AND item->>'contribution_state'='CURRENT'
    UNION ALL
    SELECT 'goal_plan',g.review_id FROM goal_plan_reviews a
      CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a.snapshot::jsonb->'branches')='array'
          THEN a.snapshot::jsonb->'branches' ELSE '[]'::jsonb END) p(item)
      JOIN goal_plan_reviews g ON g.review_id::text=item->>'subplan_review_id'
        AND g.user_id=a.user_id AND g.instance_id=a.instance_id AND g.goal_id::text=item->>'goal_id'
      WHERE surface_key='goal_plan' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
        AND item->>'subplan_review_state' IN ('CURRENT_SUFFICIENT','CURRENT_ADDITIONAL_BRANCH_NEEDED')
    UNION ALL
    SELECT 'goal_evidence',g.evidence_id FROM goal_contribution_reviews a
      JOIN goal_evidence g ON g.evidence_id=ANY(a.parent_evidence_ids)
        AND g.goal_id=a.parent_goal_id AND g.user_id=a.user_id AND g.instance_id=a.instance_id
      WHERE surface_key='goal_contribution' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
        AND a.decision='ACCEPT'
    UNION ALL
    SELECT 'goal_evidence',g.evidence_id FROM goal_plan_reviews a
      JOIN goal_evidence g ON g.evidence_id::text=a.snapshot::jsonb->>'latest_parent_report_id'
        AND g.goal_id=a.goal_id AND g.user_id=a.user_id AND g.instance_id=a.instance_id
      WHERE surface_key='goal_plan' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
        AND a.snapshot::jsonb->>'parent_report_state'='CURRENT'
    UNION ALL
    SELECT 'research_suitability',r.review_id FROM goal_strategy_selections a
      JOIN events ev ON ev.event_id=a.event_id AND ev.user_id=a.user_id AND ev.instance_id=a.instance_id
      JOIN goal_research_suitability_reviews r ON r.review_id::text=ev.payload->>'suitability_review_id'
        AND r.user_id=a.user_id AND r.instance_id=a.instance_id AND r.strategy_id=a.strategy_id
      WHERE surface_key='strategy_selection_source' AND a.user_id=uid AND a.instance_id=iid AND a.selection_id=oid
    UNION ALL
    SELECT 'goal_evidence',g.evidence_id FROM procedure_contribution_reviews a
      JOIN goal_evidence g ON g.evidence_id=a.reviewed_report_id
        AND g.goal_id=a.goal_id AND g.user_id=a.user_id AND g.instance_id=a.instance_id
      WHERE surface_key='procedure_contribution' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
        AND a.decision='ACCEPT'
    UNION ALL
    SELECT 'adaptation_decision',d.proposal_id FROM procedure_contribution_reviews a
      JOIN procedure_adaptation_decisions d ON d.variant_id=a.variant_id AND d.applied_revision=a.variant_revision
        AND d.user_id=a.user_id AND d.instance_id=a.instance_id AND d.decision='APPLY'
      WHERE surface_key='procedure_contribution' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
        AND a.decision='ACCEPT'
    UNION ALL
    SELECT 'run_step_event',e.step_event_id FROM procedure_runtime_branch_decisions a
      CROSS JOIN LATERAL jsonb_each_text(a.prefix_step_events) p(step_key,event_key)
      JOIN procedure_run_step_events e ON e.step_event_id::text=p.event_key AND e.step_id=p.step_key
        AND e.run_id=a.run_id AND e.user_id=a.user_id AND e.instance_id=a.instance_id
      WHERE surface_key='runtime_branch' AND a.user_id=uid AND a.instance_id=iid AND a.decision_id=oid
    UNION ALL
    SELECT 'runtime_branch',d.decision_id FROM procedure_run_evaluations a
      CROSS JOIN LATERAL (
          SELECT decision_id FROM procedure_runtime_branch_decisions d
          WHERE d.user_id=a.user_id AND d.instance_id=a.instance_id AND d.run_id=a.run_id
            AND d.run_version<=a.run_version ORDER BY d.run_version DESC LIMIT 1
      ) d
      WHERE surface_key='procedure_evaluation' AND a.user_id=uid AND a.instance_id=iid AND a.evaluation_id=oid
    UNION ALL
    SELECT 'template_publication',p.publication_id FROM procedure_runs a
      CROSS JOIN LATERAL workflow_template_publications(a.template_id,a.template_version) p
      WHERE surface_key='run_source' AND a.user_id=uid AND a.instance_id=iid AND a.run_id=oid
        AND p.publication_user_id=uid AND p.publication_instance_id=iid
    UNION ALL
    SELECT 'template_publication',p.publication_id FROM procedure_contribution_reviews a
      JOIN personalized_procedure_revisions v ON v.variant_id=a.variant_id AND v.revision=a.variant_revision
        AND v.user_id=a.user_id AND v.instance_id=a.instance_id
      CROSS JOIN LATERAL workflow_template_publications(v.template_id,v.template_version) p
      WHERE surface_key='procedure_contribution' AND a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
        AND a.decision='ACCEPT' AND p.publication_user_id=uid AND p.publication_instance_id=iid
    UNION ALL
    SELECT 'template_publication',p.publication_id FROM procedure_template_versions v
      CROSS JOIN LATERAL workflow_template_publications(v.template_id,v.version) p
      WHERE surface_key='template_publication' AND v.source_user_id=uid AND v.source_instance_id=iid
        AND v.published_event_id=oid AND p.publication_id<>oid
        AND p.publication_user_id=uid AND p.publication_instance_id=iid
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
    WHEN 'strategy_effectiveness' THEN EXISTS(SELECT 1 FROM goal_strategy_effectiveness_reviews a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'goal_learning' THEN EXISTS(SELECT 1 FROM goal_learning_reviews a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.learning_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'goal_contribution' THEN EXISTS(SELECT 1 FROM goal_contribution_reviews a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'goal_plan' THEN EXISTS(SELECT 1 FROM goal_plan_reviews a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'research_suitability' THEN EXISTS(SELECT 1 FROM goal_research_suitability_reviews a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'procedure_contribution' THEN EXISTS(SELECT 1 FROM procedure_contribution_reviews a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.review_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'runtime_branch' THEN EXISTS(SELECT 1 FROM procedure_runtime_branch_decisions a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.decision_id=oid
          AND conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id,a.approval_turn_id]))
    WHEN 'strategy_selection_source' THEN EXISTS(SELECT 1 FROM goal_strategy_selections a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.selection_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id])
            OR EXISTS(SELECT 1 FROM events ev JOIN memory_source_withdrawals w
                ON w.user_id=ev.user_id AND w.instance_id=ev.instance_id
                  AND w.source_turn_id::text=ev.payload->>'approval_turn_id'
                WHERE ev.user_id=uid AND ev.instance_id=iid AND ev.event_id=a.event_id
                  AND w.conversation_id=a.source_conversation_id AND (mid IS NULL OR w.memory_id=mid))))
    WHEN 'strategy_source' THEN EXISTS(SELECT 1 FROM goal_strategies a
        WHERE a.user_id=uid AND a.instance_id=iid AND a.strategy_id=oid
          AND (conversation_withdrawn_turns(uid,iid,mid,ARRAY[a.source_turn_id])
            OR EXISTS(SELECT 1 FROM events ev JOIN memory_source_withdrawals w
                ON w.user_id=ev.user_id AND w.instance_id=ev.instance_id
                  AND w.source_turn_id::text=ev.payload->>'approval_turn_id'
                WHERE ev.user_id=uid AND ev.instance_id=iid AND ev.event_id=a.created_event_id
                  AND w.conversation_id=a.source_conversation_id AND (mid IS NULL OR w.memory_id=mid))))
    WHEN 'template_publication' THEN EXISTS(SELECT 1 FROM procedure_template_versions a
        WHERE a.source_user_id=uid AND a.source_instance_id=iid AND a.published_event_id=oid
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
    IF NEW.outcome='TEMPLATE_PUBLICATION_EXCLUDED' AND
        (SELECT count(*) FROM procedure_template_versions v WHERE v.source_user_id=NEW.user_id
            AND v.source_instance_id=NEW.instance_id AND v.published_event_id=NEW.object_id)<>1 THEN
        RAISE EXCEPTION 'exact shared publication identity unavailable';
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
                          AND decision->'identity'->>'surface' IN ('goal_evidence','goal_assessment','research_authorization','synthesis_authorization','strategy_effectiveness','goal_learning','goal_contribution','goal_plan','research_suitability')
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
                          AND decision->'identity'->>'surface' IN ('run_step_event','procedure_evaluation','procedure_proposal','agent_authorization','adaptation_decision','procedure_contribution','runtime_branch','template_publication')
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
              AND workflow_shared_template_current(v.template_id,v.template_version)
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

CREATE OR REPLACE FUNCTION workflow_run_base_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_runs r
        WHERE r.run_id=rid AND r.user_id=uid AND r.instance_id=iid
          AND workflow_shared_template_current(r.template_id,r.template_version)
          AND workflow_source_current(uid,iid,r.source_conversation_id,r.source_turn_id,r.approval_turn_id)
          AND (r.variant_id IS NULL OR workflow_variant_current(uid,iid,r.variant_id,r.variant_revision))
          AND (r.task_id IS NULL OR workflow_task_plan_current(uid,iid,r.task_id))
          AND NOT EXISTS (
              SELECT 1 FROM procedure_run_steps s
              WHERE s.run_id=r.run_id AND s.user_id=uid AND s.instance_id=iid
                AND s.status NOT IN ('NOT_STARTED','NEEDS_REVIEW')
                AND NOT (s.status IN ('AWAITING_DECISION','SKIPPED')
                         AND s.step_id IS NOT DISTINCT FROM r.runtime_optional_step_id)
                AND NOT workflow_step_event_current(uid,iid,s.last_step_event_id))
    )
$$;

CREATE OR REPLACE FUNCTION workflow_runtime_branch_state(uid uuid,iid uuid,rid uuid)
RETURNS text LANGUAGE sql AS $$
    SELECT COALESCE((
        SELECT CASE
            WHEN r.runtime_optional_step_id IS NULL THEN 'NONE'
            WHEN s.step_id IS NULL OR s.executor<>'USER' THEN 'REASSESSMENT_REQUIRED'
            WHEN d.decision_id IS NULL THEN
                CASE WHEN s.status='AWAITING_DECISION' THEN 'PENDING'
                     ELSE 'REASSESSMENT_REQUIRED' END
            WHEN d.step_id<>s.step_id OR d.run_version>r.version
                 OR workflow_retention_dependency(uid,iid,d.decision_id,NULL,'runtime_branch')
                 OR NOT workflow_source_current(uid,iid,d.source_conversation_id,d.source_turn_id,d.approval_turn_id)
                 OR NOT EXISTS (
                    SELECT 1 FROM events e WHERE e.event_id=d.event_id
                      AND e.user_id=uid AND e.instance_id=iid
                      AND e.event_type='procedure.run.branch.decided.v1'
                      AND e.trust_level='AUTHENTICATED_USER'
                      AND e.payload->>'run_id'=r.run_id::text
                      AND e.payload->>'step_id'=d.step_id
                      AND e.payload->>'decision_id'=d.decision_id::text
                      AND e.payload->>'decision'=d.decision
                      AND e.payload->>'revision'=d.revision::text
                      AND e.payload->>'run_version'=d.run_version::text
                      AND e.payload->>'source_turn_id'=d.source_turn_id::text
                      AND e.payload->>'approval_turn_id'=d.approval_turn_id::text
                      AND e.payload->'prefix_step_events'=d.prefix_step_events)
                 OR EXISTS (
                    SELECT 1 FROM procedure_run_steps p WHERE p.run_id=r.run_id
                      AND p.user_id=uid AND p.instance_id=iid AND p.step_id<>s.step_id
                      AND (p.status<>'USER_CONFIRMED' OR p.last_step_event_id IS NULL
                           OR NOT workflow_step_event_current(uid,iid,p.last_step_event_id)))
                 OR d.prefix_step_events IS DISTINCT FROM (
                    SELECT COALESCE(jsonb_object_agg(p.step_id,p.last_step_event_id::text),'{}'::jsonb)
                    FROM procedure_run_steps p WHERE p.run_id=r.run_id
                      AND p.user_id=uid AND p.instance_id=iid AND p.step_id<>s.step_id)
                 OR (d.decision='SKIP' AND s.status<>'SKIPPED')
                 OR (d.decision='INCLUDE' AND s.status IN ('AWAITING_DECISION','SKIPPED'))
            THEN 'REASSESSMENT_REQUIRED'
            ELSE d.decision END
        FROM procedure_runs r
        LEFT JOIN procedure_run_steps s ON s.run_id=r.run_id AND s.step_id=r.runtime_optional_step_id
            AND s.user_id=uid AND s.instance_id=iid
        LEFT JOIN LATERAL (
            SELECT * FROM procedure_runtime_branch_decisions d
            WHERE d.run_id=r.run_id AND d.user_id=uid AND d.instance_id=iid
            ORDER BY revision DESC LIMIT 1
        ) d ON true
        WHERE r.run_id=rid AND r.user_id=uid AND r.instance_id=iid
    ),'REASSESSMENT_REQUIRED')
$$;

CREATE OR REPLACE FUNCTION workflow_evaluation_current(uid uuid,iid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_run_evaluations e
        JOIN procedure_runs r ON r.run_id=e.run_id AND r.user_id=e.user_id AND r.instance_id=e.instance_id
        WHERE e.evaluation_id=eid AND e.user_id=uid AND e.instance_id=iid
          AND workflow_shared_template_current(r.template_id,r.template_version)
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

CREATE OR REPLACE FUNCTION goal_proposal_evidence_current(uid uuid,iid uuid,pid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (SELECT 1 FROM goal_subgoal_proposals p
       WHERE p.user_id=uid AND p.instance_id=iid AND p.proposal_id=pid
       AND CASE WHEN p.input_evidence_ids IS NOT NULL THEN
           goal_evidence_current(uid,iid,p.parent_goal_id,p.input_evidence_ids)
       ELSE NOT EXISTS (SELECT 1 FROM goal_autonomy_jobs j
           WHERE j.user_id=uid AND j.instance_id=iid AND j.proposal_id=pid)
       END
       AND EXISTS (
           SELECT 1 FROM events e
           WHERE e.event_id=p.created_event_id AND e.user_id=uid AND e.instance_id=iid
           AND CASE WHEN e.payload ? 'plan_review_id' THEN EXISTS (
               SELECT 1 FROM goal_autonomy_jobs j JOIN goal_plan_reviews r
                 ON r.review_id=j.plan_review_id AND r.goal_id=j.goal_id
                 AND r.user_id=j.user_id AND r.instance_id=j.instance_id
               JOIN events re ON re.event_id=r.event_id AND re.user_id=r.user_id
                 AND re.instance_id=r.instance_id
               WHERE j.user_id=uid AND j.instance_id=iid AND j.proposal_id=pid
                 AND j.goal_id=p.parent_goal_id AND j.parent_version=p.expected_parent_version
                 AND j.status='PROPOSED' AND j.proposed_goal_id=p.proposed_goal_id
                 AND e.payload->>'plan_review_id'=r.review_id::text
                 AND r.goal_version=j.parent_version AND r.decision='ADDITIONAL_BRANCH_NEEDED'
                 AND NOT workflow_retention_dependency(uid,iid,r.review_id,NULL,'goal_plan')
                 AND re.event_type='goal.plan.reviewed.v1' AND re.trust_level='AUTHENTICATED_USER'
                 AND re.payload->>'review_id'=r.review_id::text
                 AND re.payload->>'snapshot_sha256'=r.snapshot_sha256
                 AND re.payload->>'decision'=r.decision
                 AND workflow_source_current(uid,iid,r.source_conversation_id,
                                               r.source_turn_id,r.approval_turn_id)
           ) ELSE NOT EXISTS (
               SELECT 1 FROM goal_autonomy_jobs j WHERE j.user_id=uid AND j.instance_id=iid
                 AND j.proposal_id=pid AND j.plan_review_id IS NOT NULL
           ) END
       ))
$$;

CREATE OR REPLACE FUNCTION research_selection_review_current(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    WITH head AS (
        SELECT s.goal_id,s.goal_version,s.source_conversation_id,s.source_turn_id,
               e.payload,e.event_type,e.trust_level
        FROM goal_strategy_selections s JOIN events e ON e.event_id=s.event_id
            AND e.user_id=s.user_id AND e.instance_id=s.instance_id
        WHERE s.strategy_id=sid AND s.user_id=uid AND s.instance_id=iid
        ORDER BY s.goal_version DESC LIMIT 1
    )
    SELECT NOT EXISTS(SELECT 1 FROM head WHERE payload ? 'suitability_review_id')
       OR EXISTS (
           SELECT 1 FROM head h
           JOIN goal_research_suitability_reviews r ON r.review_id::text=h.payload->>'suitability_review_id'
               AND r.strategy_id=sid AND r.goal_id=h.goal_id AND r.user_id=uid AND r.instance_id=iid
           JOIN events e ON e.event_id=r.event_id AND e.user_id=r.user_id AND e.instance_id=r.instance_id
           JOIN conversation_turns approval ON approval.turn_id::text=h.payload->>'approval_turn_id'
               AND approval.conversation_id=h.source_conversation_id
               AND approval.user_id=uid AND approval.instance_id=iid
           WHERE h.event_type='goal.strategy.selected.v1' AND h.trust_level='AUTHENTICATED_USER'
             AND h.payload->>'goal_id'=h.goal_id::text
             AND h.payload->>'strategy_id'=sid::text
             AND h.payload->>'goal_version'=h.goal_version::text
             AND h.payload->>'source_turn_id'=h.source_turn_id::text
             AND approval.turn_id<>h.source_turn_id
             AND workflow_source_current(uid,iid,h.source_conversation_id,h.source_turn_id,approval.turn_id)
             AND r.decision='CONSIDER' AND r.goal_version=h.goal_version-1
             AND NOT workflow_retention_dependency(uid,iid,r.review_id,NULL,'research_suitability')
             AND h.payload->>'suitability_snapshot_sha256'=r.snapshot_sha256
             AND e.event_type='goal.research.suitability_reviewed.v1' AND e.trust_level='AUTHENTICATED_USER'
             AND e.payload=jsonb_build_object(
                 'review_id',r.review_id::text,'goal_id',r.goal_id::text,'strategy_id',r.strategy_id::text,
                 'goal_version',r.goal_version,'review_revision',r.review_revision,
                 'snapshot_sha256',r.snapshot_sha256,'notes_sha256',r.notes_sha256,'decision',r.decision,
                 'previous_review_id',r.previous_review_id::text,'source_turn_id',r.source_turn_id::text,
                 'approval_turn_id',r.approval_turn_id::text,'independently_verified_suitability',false,
                 'independently_verified_effectiveness',false,'dispatch_authorized',false,'strategy_changed',false)
             AND workflow_source_current(uid,iid,r.source_conversation_id,r.source_turn_id,r.approval_turn_id)
             AND NOT EXISTS(SELECT 1 FROM goal_research_suitability_reviews newer
                 WHERE newer.strategy_id=sid AND newer.goal_id=r.goal_id AND newer.user_id=uid
                   AND newer.instance_id=iid AND newer.review_revision>r.review_revision)
       )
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
    ELSIF TG_TABLE_NAME='procedure_template_versions' THEN
        uid:=NEW.source_user_id; iid:=NEW.source_instance_id;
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
        WHEN 'goal_strategy_effectiveness_reviews' THEN oid:=NEW.review_id; kind:='strategy_effectiveness';
        WHEN 'goal_learning_reviews' THEN oid:=NEW.learning_id; kind:='goal_learning';
        WHEN 'goal_contribution_reviews' THEN oid:=NEW.review_id; kind:='goal_contribution';
        WHEN 'goal_plan_reviews' THEN oid:=NEW.review_id; kind:='goal_plan';
        WHEN 'goal_research_suitability_reviews' THEN oid:=NEW.review_id; kind:='research_suitability';
        WHEN 'procedure_contribution_reviews' THEN oid:=NEW.review_id; kind:='procedure_contribution';
        WHEN 'procedure_runtime_branch_decisions' THEN oid:=NEW.decision_id; kind:='runtime_branch';
        WHEN 'procedure_template_versions' THEN oid:=NEW.published_event_id; kind:='template_publication';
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

CREATE CONSTRAINT TRIGGER zz_workflow_retention_strategy_effectiveness
    AFTER INSERT ON goal_strategy_effectiveness_reviews DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_goal_learning
    AFTER INSERT ON goal_learning_reviews DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_goal_contribution
    AFTER INSERT ON goal_contribution_reviews DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_goal_plan
    AFTER INSERT ON goal_plan_reviews DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_research_suitability
    AFTER INSERT ON goal_research_suitability_reviews DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_procedure_contribution
    AFTER INSERT ON procedure_contribution_reviews DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_runtime_branch
    AFTER INSERT ON procedure_runtime_branch_decisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();
CREATE CONSTRAINT TRIGGER zz_workflow_retention_template_publication
    AFTER INSERT ON procedure_template_versions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_workflow_retention();

-- Cross-scope late use fence, separate from same-scope withdrawal proof.
CREATE FUNCTION fence_shared_template_use() RETURNS trigger LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    tid uuid;
    ver integer;
    rid uuid;
    uid uuid;
    iid uuid;
BEGIN
    IF TG_TABLE_NAME IN ('procedure_template_versions','personalized_procedure_revisions','procedure_runs') THEN
        tid:=NEW.template_id;
        IF TG_TABLE_NAME='procedure_template_versions' THEN ver:=NEW.version;
        ELSE ver:=NEW.template_version; END IF;
    ELSIF TG_TABLE_NAME='procedure_agent_operation_results' THEN
        SELECT a.user_id,a.instance_id,a.run_id INTO uid,iid,rid
          FROM procedure_agent_operation_authorizations a WHERE a.operation_id=NEW.operation_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'procedure result source unavailable'; END IF;
    ELSIF TG_TABLE_NAME='procedure_run_step_events' THEN
        IF NEW.kind='CORRECTED' THEN RETURN NULL; END IF;
        uid:=NEW.user_id; iid:=NEW.instance_id; rid:=NEW.run_id;
    ELSE
        uid:=NEW.user_id; iid:=NEW.instance_id; rid:=NEW.run_id;
    END IF;
    IF (tid IS NOT NULL AND NOT lock_shared_template_evidence(tid,ver))
        OR (rid IS NOT NULL AND NOT lock_shared_run_evidence(uid,iid,rid))
        OR (tid IS NULL AND rid IS NULL) THEN
        RAISE EXCEPTION 'shared procedure publication evidence requires reassessment'
            USING ERRCODE='P7501';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER zz_shared_template_use_publication
    AFTER INSERT ON procedure_template_versions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_shared_template_use();
CREATE CONSTRAINT TRIGGER zz_shared_template_use_variant_revision
    AFTER INSERT ON personalized_procedure_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_shared_template_use();
CREATE CONSTRAINT TRIGGER zz_shared_template_use_run
    AFTER INSERT ON procedure_runs DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_shared_template_use();
CREATE CONSTRAINT TRIGGER zz_shared_template_use_agent_authorization
    AFTER INSERT ON procedure_agent_operation_authorizations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_shared_template_use();
CREATE CONSTRAINT TRIGGER zz_shared_template_use_agent_result
    AFTER INSERT ON procedure_agent_operation_results DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_shared_template_use();
CREATE CONSTRAINT TRIGGER zz_shared_template_use_step_event
    AFTER INSERT ON procedure_run_step_events DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_shared_template_use();
CREATE CONSTRAINT TRIGGER zz_shared_template_use_evaluation
    AFTER INSERT ON procedure_run_evaluations DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_shared_template_use();
CREATE CONSTRAINT TRIGGER zz_shared_template_use_branch
    AFTER INSERT ON procedure_runtime_branch_decisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION fence_shared_template_use();
