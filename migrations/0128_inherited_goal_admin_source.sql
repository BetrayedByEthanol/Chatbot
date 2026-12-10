-- Delegated children inherit source identity, never direct user approval.
ALTER TABLE goal_records ADD COLUMN inherited_admin_approval_id uuid;
ALTER TABLE goal_records DROP CONSTRAINT goal_origin_exact_source;
ALTER TABLE goal_records ADD CONSTRAINT goal_origin_exact_source CHECK (
    (admin_approval_id IS NULL AND inherited_admin_approval_id IS NULL
     AND source_conversation_id IS NOT NULL AND source_turn_id IS NOT NULL AND source_quote IS NOT NULL)
    OR (admin_approval_id IS NOT NULL AND inherited_admin_approval_id IS NULL
     AND creation_authority='USER_APPROVED'
     AND source_conversation_id IS NULL AND source_turn_id IS NULL AND source_quote IS NULL)
    OR (admin_approval_id IS NULL AND inherited_admin_approval_id IS NOT NULL
     AND creation_authority IN ('DELEGATED_MILESTONE','DELEGATED_VERIFIED','DELEGATED_REVIEWED')
     AND parent_goal_id IS NOT NULL
     AND source_conversation_id IS NULL AND source_turn_id IS NULL AND source_quote IS NULL));
ALTER TABLE goal_records ADD FOREIGN KEY(user_id,instance_id,inherited_admin_approval_id)
    REFERENCES goal_admin_approvals(user_id,instance_id,request_id);
