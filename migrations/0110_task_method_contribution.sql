-- F12.4: explicit negative linked-method review; old positive payloads stay unchanged.
ALTER TABLE procedure_contribution_reviews ADD COLUMN decision text NOT NULL DEFAULT 'ACCEPT'
    CHECK (decision IN ('ACCEPT','RETIRE'));
ALTER TABLE procedure_contribution_reviews ADD CONSTRAINT procedure_review_retirement_shape
    CHECK (decision<>'RETIRE' OR (previous_review_id IS NOT NULL AND obstacle_context_sha256 IS NULL
                                 AND reviewed_report_id IS NULL));

-- Task-bound method reviews live in the immutable Procedure owner journal.
CREATE INDEX task_method_contribution_head_idx
    ON events (user_id,instance_id,(payload->>'run_id'),stream_sequence DESC)
    WHERE event_type='procedure.task_method.contribution.reviewed.v1';
