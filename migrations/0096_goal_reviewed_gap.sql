-- Reviewed coverage is a planning input, never a new execution grant.
ALTER TABLE goal_autonomy_jobs ADD COLUMN plan_review_id uuid;
ALTER TABLE goal_autonomy_jobs ADD FOREIGN KEY(plan_review_id,goal_id,user_id,instance_id)
  REFERENCES goal_plan_reviews(review_id,goal_id,user_id,instance_id);
CREATE INDEX goal_plan_reviews_scope_head_idx ON goal_plan_reviews
  (user_id,instance_id,goal_id,review_revision DESC);
CREATE INDEX goal_autonomy_reviewed_gap_idx ON goal_autonomy_jobs
  (user_id,instance_id,plan_review_id) WHERE plan_review_id IS NOT NULL;
CREATE TRIGGER immutable_goal_job_plan_review
  BEFORE UPDATE OF plan_review_id ON goal_autonomy_jobs
  FOR EACH ROW WHEN (OLD.plan_review_id IS DISTINCT FROM NEW.plan_review_id)
  EXECUTE FUNCTION reject_procedure_history_mutation();

-- Historical accepted contribution retains the exact originating gap's
-- source/approval, not the current coverage snapshot (consumed by adoption).
-- The full snapshot is checked before proposal and semantic admission.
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
