-- Exact negative-only owner withdrawals. Historical stage and completed evidence are immutable.
ALTER TABLE operational_admin_approvals DROP CONSTRAINT operational_admin_action_v4;
ALTER TABLE operational_admin_approvals DROP CONSTRAINT operational_admin_result_v4;
ALTER TABLE operational_admin_approvals ADD CONSTRAINT operational_admin_action_v5
    CHECK(action IN ('CANCEL_TASK','CANCEL_OPERATION','RESUME_OPERATION','ENABLE_CAPABILITY','DISABLE_CAPABILITY',
        'RETRACT_MEMORY','CORRECT_MEMORY_FROM_TURN','REJECT_REFLECTION','DISMISS_AFFECT','REQUEST_MEMORY_ERASURE',
        'RENAME_PERSONA','REVOKE_PROCEDURE_GRANT','REVOKE_RESEARCH_GRANT','REVOKE_SYNTHESIS_GRANT'));
ALTER TABLE operational_admin_approvals ADD CHECK(
    action NOT IN ('REVOKE_RESEARCH_GRANT','REVOKE_SYNTHESIS_GRANT') OR expected_version=1);
ALTER TABLE operational_admin_approvals ADD CONSTRAINT operational_admin_result_v5 CHECK (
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
          OR (action IN ('REVOKE_PROCEDURE_GRANT','REVOKE_RESEARCH_GRANT','REVOKE_SYNTHESIS_GRANT') AND result_status='INVALIDATED'))));

CREATE TABLE research_admin_grant_withdrawals (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    kind text NOT NULL CHECK(kind IN ('RESEARCH_GRANT','SYNTHESIS_GRANT')),
    target_id uuid NOT NULL,
    research_id uuid,
    synthesis_id uuid,
    request_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,kind,target_id),
    CHECK((kind='RESEARCH_GRANT' AND research_id IS NOT NULL AND research_id=target_id AND synthesis_id IS NULL)
       OR (kind='SYNTHESIS_GRANT' AND synthesis_id IS NOT NULL AND synthesis_id=target_id AND research_id IS NULL)),
    FOREIGN KEY(research_id,user_id,instance_id)
        REFERENCES external_strategy_research(research_id,user_id,instance_id),
    FOREIGN KEY(synthesis_id,user_id,instance_id)
        REFERENCES research_synthesis_jobs(synthesis_id,user_id,instance_id),
    FOREIGN KEY(user_id,instance_id,request_id,event_id,target_id)
        REFERENCES operational_admin_approvals(user_id,instance_id,request_id,event_id,target_id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE TRIGGER immutable_research_admin_grant_withdrawals BEFORE UPDATE OR DELETE
    ON research_admin_grant_withdrawals FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();
