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
