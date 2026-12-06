-- Preserve legacy windowed drafts byte-for-byte; permit explicit user
-- experience before any reviewed outcome exists. All window pins are absent
-- together. No fabricated dates or retrospective association.
ALTER TABLE goal_strategy_feedback_drafts
    ALTER COLUMN window_start_at DROP NOT NULL,
    ALTER COLUMN window_end_at DROP NOT NULL,
    ALTER COLUMN outcome_assessment_id DROP NOT NULL;
ALTER TABLE goal_strategy_feedback_drafts ADD CONSTRAINT strategy_feedback_window_shape
    CHECK ((window_start_at IS NULL AND window_end_at IS NULL AND outcome_assessment_id IS NULL
            AND previous_review_id IS NULL)
        OR (window_start_at IS NOT NULL AND window_end_at IS NOT NULL AND outcome_assessment_id IS NOT NULL
            AND window_start_at<window_end_at AND window_end_at<=source_at));
ALTER TABLE procedure_guidance_responses DROP CONSTRAINT procedure_guidance_responses_kind_check;
ALTER TABLE procedure_guidance_responses ADD CONSTRAINT procedure_guidance_responses_kind_check
    CHECK(kind IN ('GUIDE','REVIEW','REPORT','PAUSE','RESUME','CANCEL','STATUS',
                   'BRANCH_QUESTION','BRANCH_INCLUDE','BRANCH_SKIP','DIAGNOSIS','CORRECTION'));
ALTER TABLE procedure_guidance_responses ADD CONSTRAINT correction_guidance_step_check
    CHECK(kind<>'CORRECTION' OR step_id IS NOT NULL);

-- Generic diagnostic observations require the exact delivered question
-- and source to remain eligible. The reference lives in the immutable owner
-- event; older typed and explicit diagnosis evaluations keep their contract.
CREATE FUNCTION workflow_diagnostic_reference_current(uid uuid,iid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_run_evaluations e JOIN events ev
          ON ev.event_id=e.event_id AND ev.user_id=e.user_id AND ev.instance_id=e.instance_id
        WHERE e.evaluation_id=eid AND e.user_id=uid AND e.instance_id=iid
          AND (NOT (ev.payload ? 'context_reference_response_id') OR EXISTS (
              SELECT 1 FROM procedure_guidance_responses g
              JOIN conversation_responses r ON r.response_id=g.response_id AND r.user_id=g.user_id
                AND r.instance_id=g.instance_id AND r.conversation_id=g.conversation_id AND r.turn_id=g.turn_id
              JOIN conversation_turns p ON p.turn_id=g.turn_id AND p.conversation_id=g.conversation_id
                AND p.user_id=g.user_id AND p.instance_id=g.instance_id
              JOIN conversation_turns t ON t.turn_id=e.source_turn_id AND t.conversation_id=e.source_conversation_id
                AND t.user_id=e.user_id AND t.instance_id=e.instance_id
              JOIN procedure_evaluation_step_evidence pin ON pin.evaluation_id=e.evaluation_id
                AND pin.run_id=e.run_id AND pin.step_id=g.step_id AND pin.user_id=uid AND pin.instance_id=iid
              JOIN procedure_run_step_events s ON s.step_event_id=pin.step_event_id
                AND s.run_id=pin.run_id AND s.step_id=pin.step_id AND s.user_id=uid AND s.instance_id=iid
              WHERE g.response_id::text=ev.payload->>'context_reference_response_id'
                AND g.user_id=uid AND g.instance_id=iid AND g.run_id=e.run_id
                AND g.run_version=e.run_version AND g.step_version=s.step_version
                AND g.kind='DIAGNOSIS' AND g.bound_at IS NOT NULL AND g.bound_at<=t.created_at
                AND p.conversation_id=t.conversation_id AND p.sequence+1=t.sequence
                AND p.selection_generation=t.selection_generation AND r.selection_generation=t.selection_generation
                AND r.delivery_status='DELIVERED' AND r.delivered_at<=t.created_at
                AND t.created_at<=r.delivered_at+interval '1 day'
                AND workflow_source_current(uid,iid,p.conversation_id,p.turn_id,NULL)
                AND response_raw_lineage_current(r.response_id,uid,iid)
          ))
    )
$$;

CREATE OR REPLACE FUNCTION workflow_evaluation_current(uid uuid,iid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_run_evaluations e
        JOIN procedure_runs r ON r.run_id=e.run_id AND r.user_id=e.user_id AND r.instance_id=e.instance_id
        WHERE e.evaluation_id=eid AND e.user_id=uid AND e.instance_id=iid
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
