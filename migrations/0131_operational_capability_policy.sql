-- F5c2: capability restriction is not a capability grant.
-- Existing operations are pinned to implicit enabled revision zero.
ALTER TABLE operational_admin_approvals DROP CONSTRAINT operational_admin_approvals_action_check;
ALTER TABLE operational_admin_approvals ADD CONSTRAINT operational_admin_action_v2
    CHECK(action IN ('CANCEL_TASK','CANCEL_OPERATION','RESUME_OPERATION','ENABLE_CAPABILITY','DISABLE_CAPABILITY'));
-- Replace the original result invariant, without relying on the generated
-- name of the multi-column check.
DO $$
DECLARE n text;
BEGIN
    SELECT conname INTO STRICT n FROM pg_constraint
    WHERE conrelid='operational_admin_approvals'::regclass AND contype='c'
      AND pg_get_constraintdef(oid) LIKE '%result_status%';
    EXECUTE format('ALTER TABLE operational_admin_approvals DROP CONSTRAINT %I',n);
END $$;
ALTER TABLE operational_admin_approvals ADD CONSTRAINT operational_admin_result_v2 CHECK (
    (approved_at IS NULL AND result_version IS NULL AND result_status IS NULL AND event_id IS NULL)
    OR (approved_at IS NOT NULL AND result_version IS NOT NULL AND result_version=expected_version+1
        AND result_status IS NOT NULL AND event_id IS NOT NULL
        AND approved_at>=created_at AND approved_at<expires_at
        AND ((action='CANCEL_TASK' AND result_status='CANCELLED')
          OR (action='CANCEL_OPERATION' AND result_status IN ('CANCELLED','CANCEL_REQUESTED','OUTCOME_UNKNOWN'))
          OR (action='RESUME_OPERATION' AND result_status='QUEUED')
          OR (action='ENABLE_CAPABILITY' AND result_status='ENABLED')
          OR (action='DISABLE_CAPABILITY' AND result_status='DISABLED'))));
ALTER TABLE operational_admin_approvals ADD UNIQUE(user_id,instance_id,request_id,event_id);

CREATE TABLE operational_capability_policy (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    capability text NOT NULL CHECK(capability IN ('clock.now.v1','text.statistics.v1',
        'procedure.agent.text.statistics.v1','research.crossref.v1','research.europe-pmc.synthesis.v1')),
    revision bigint NOT NULL CHECK(revision>=1),
    enabled boolean NOT NULL,
    request_id uuid NOT NULL,
    event_id uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,capability),
    FOREIGN KEY(user_id,instance_id) REFERENCES persona_instances(user_id,id),
    FOREIGN KEY(user_id,instance_id,request_id,event_id)
        REFERENCES operational_admin_approvals(user_id,instance_id,request_id,event_id)
        DEFERRABLE INITIALLY DEFERRED
);
ALTER TABLE operations ADD COLUMN capability_policy_revision bigint NOT NULL DEFAULT 0
    CHECK(capability_policy_revision>=0);
-- The Procedure route also depends on the underlying registered text tool.
ALTER TABLE operations ADD COLUMN underlying_capability_revision bigint NOT NULL DEFAULT 0
    CHECK(underlying_capability_revision>=0);
