-- Bounded selected-persona metadata configuration and individual grant withdrawal.
-- Neither action changes stable persona identity, role, selection or grants execution.
ALTER TABLE operational_admin_approvals DROP CONSTRAINT operational_admin_action_v3;
ALTER TABLE operational_admin_approvals DROP CONSTRAINT operational_admin_result_v3;
ALTER TABLE operational_admin_approvals ADD CONSTRAINT operational_admin_action_v4
    CHECK(action IN ('CANCEL_TASK','CANCEL_OPERATION','RESUME_OPERATION','ENABLE_CAPABILITY','DISABLE_CAPABILITY',
        'RETRACT_MEMORY','CORRECT_MEMORY_FROM_TURN','REJECT_REFLECTION','DISMISS_AFFECT','REQUEST_MEMORY_ERASURE',
        'RENAME_PERSONA','REVOKE_PROCEDURE_GRANT'));
ALTER TABLE operational_admin_approvals ADD COLUMN new_label text;
ALTER TABLE operational_admin_approvals ADD CHECK((action='RENAME_PERSONA')=(new_label IS NOT NULL));
ALTER TABLE operational_admin_approvals ADD CHECK(new_label IS NULL OR char_length(btrim(new_label)) BETWEEN 1 AND 80);
ALTER TABLE operational_admin_approvals ADD CHECK(action<>'RENAME_PERSONA' OR target_id=instance_id);
ALTER TABLE operational_admin_approvals ADD CHECK(action<>'REVOKE_PROCEDURE_GRANT' OR expected_version=1);
ALTER TABLE operational_admin_approvals ADD CONSTRAINT operational_admin_result_v4 CHECK (
    (approved_at IS NULL AND result_version IS NULL AND result_status IS NULL AND event_id IS NULL)
    OR (approved_at IS NOT NULL AND result_version IS NOT NULL
        AND result_version=expected_version+CASE WHEN action='REQUEST_MEMORY_ERASURE' THEN 0 ELSE 1 END
        AND result_status IS NOT NULL AND event_id IS NOT NULL
        AND approved_at>=created_at AND approved_at<expires_at
        AND ((action='CANCEL_TASK' AND result_status='CANCELLED')
          OR (action='CANCEL_OPERATION' AND result_status IN ('CANCELLED','CANCEL_REQUESTED','OUTCOME_UNKNOWN'))
          OR (action='RESUME_OPERATION' AND result_status='QUEUED')
          OR (action='ENABLE_CAPABILITY' AND result_status='ENABLED')
          OR (action='DISABLE_CAPABILITY' AND result_status='DISABLED')
          OR (action='RETRACT_MEMORY' AND result_status='RETRACTED')
          OR (action='CORRECT_MEMORY_FROM_TURN' AND result_status='ACTIVE')
          OR (action='REJECT_REFLECTION' AND result_status='REJECTED')
          OR (action='DISMISS_AFFECT' AND result_status='DISMISSED')
          OR (action='REQUEST_MEMORY_ERASURE' AND result_status='ERASURE_PENDING')
          OR (action='RENAME_PERSONA' AND result_status='CONFIGURED')
          OR (action='REVOKE_PROCEDURE_GRANT' AND result_status='INVALIDATED'))));

ALTER TABLE procedure_agent_operation_authorizations ADD UNIQUE(user_id,instance_id,operation_id);
CREATE TABLE procedure_admin_grant_withdrawals (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    operation_id uuid NOT NULL,
    request_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,operation_id),
    FOREIGN KEY(user_id,instance_id,operation_id)
        REFERENCES procedure_agent_operation_authorizations(user_id,instance_id,operation_id),
    FOREIGN KEY(user_id,instance_id,request_id,event_id,operation_id)
        REFERENCES operational_admin_approvals(user_id,instance_id,request_id,event_id,target_id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE TRIGGER immutable_procedure_admin_grant_withdrawals BEFORE UPDATE OR DELETE
    ON procedure_admin_grant_withdrawals FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();
