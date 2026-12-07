-- F8.7: explicit material report pin on the existing immutable review.
-- Existing approvals, variants, runs, tasks and grants are never rewritten.
-- Scope and exact approved Goal version are checked by the Procedure owner.
ALTER TABLE procedure_contribution_reviews
    ADD COLUMN reviewed_report_id uuid REFERENCES goal_evidence(evidence_id);
