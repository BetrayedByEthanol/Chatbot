-- Preserve the existing arbitration head and scheduler; add an exact
-- alternative source, not a second priority mechanism.
ALTER TABLE goal_admin_approvals DROP CONSTRAINT goal_admin_approvals_action_check;
ALTER TABLE goal_admin_approvals ADD CONSTRAINT goal_admin_approvals_action_check
    CHECK(action IN ('CREATE_GOAL','SET_STATUS','SET_ARBITRATION'));
ALTER TABLE goal_admin_approvals ADD UNIQUE(user_id,instance_id,request_id,event_id);
ALTER TABLE goal_arbitrations
    ALTER COLUMN source_conversation_id DROP NOT NULL,
    ALTER COLUMN source_turn_id DROP NOT NULL,
    ALTER COLUMN approval_turn_id DROP NOT NULL,
    ADD COLUMN admin_approval_id uuid,
    ADD CONSTRAINT goal_arbitration_exact_source CHECK (
        (admin_approval_id IS NULL AND source_conversation_id IS NOT NULL
         AND source_turn_id IS NOT NULL AND approval_turn_id IS NOT NULL)
        OR (admin_approval_id IS NOT NULL AND source_conversation_id IS NULL
         AND source_turn_id IS NULL AND approval_turn_id IS NULL)),
    ADD FOREIGN KEY(user_id,instance_id,admin_approval_id,event_id)
        REFERENCES goal_admin_approvals(user_id,instance_id,request_id,event_id)
        DEFERRABLE INITIALLY DEFERRED;
