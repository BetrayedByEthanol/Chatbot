-- Reuse exact authenticated approval; no private text in administrative receipts.
ALTER TABLE operational_admin_approvals DROP CONSTRAINT operational_admin_action_v2;
ALTER TABLE operational_admin_approvals DROP CONSTRAINT operational_admin_result_v2;
ALTER TABLE operational_admin_approvals ADD CONSTRAINT operational_admin_action_v3
    CHECK(action IN ('CANCEL_TASK','CANCEL_OPERATION','RESUME_OPERATION','ENABLE_CAPABILITY','DISABLE_CAPABILITY',
        'RETRACT_MEMORY','CORRECT_MEMORY_FROM_TURN','REJECT_REFLECTION','DISMISS_AFFECT','REQUEST_MEMORY_ERASURE'));
ALTER TABLE operational_admin_approvals ADD COLUMN evidence_turn_id uuid;
ALTER TABLE operational_admin_approvals ADD CHECK((action='CORRECT_MEMORY_FROM_TURN')=(evidence_turn_id IS NOT NULL));
ALTER TABLE operational_admin_approvals ADD FOREIGN KEY(session_conversation_id,evidence_turn_id,user_id,instance_id)
    REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id);
ALTER TABLE operational_admin_approvals ADD CONSTRAINT operational_admin_result_v3 CHECK (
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
          OR (action='REQUEST_MEMORY_ERASURE' AND result_status='ERASURE_PENDING'))));
ALTER TABLE operational_admin_approvals ADD UNIQUE(user_id,instance_id,request_id,event_id,target_id);

-- Original source evidence and the administrative authorization are distinct.
ALTER TABLE memory_revisions ADD COLUMN admin_approval_id uuid;
ALTER TABLE memory_revisions ADD FOREIGN KEY(user_id,instance_id,admin_approval_id,event_id,memory_id)
    REFERENCES operational_admin_approvals(user_id,instance_id,request_id,event_id,target_id)
    DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE cognitive_reflections ADD COLUMN review_version bigint NOT NULL DEFAULT 1 CHECK(review_version>=1);
CREATE FUNCTION advance_reflection_review_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.review_status IS DISTINCT FROM OLD.review_status THEN
        NEW.review_version=OLD.review_version+1;
    ELSE
        NEW.review_version=OLD.review_version;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER advance_reflection_review_version BEFORE UPDATE ON cognitive_reflections
    FOR EACH ROW EXECUTE FUNCTION advance_reflection_review_version();
ALTER TABLE cognitive_reflections ADD UNIQUE(user_id,instance_id,reflection_id);
CREATE TABLE cognitive_admin_rejections (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    reflection_id uuid NOT NULL,
    review_version bigint NOT NULL CHECK(review_version>=2),
    request_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,reflection_id,review_version),
    FOREIGN KEY(user_id,instance_id,reflection_id)
        REFERENCES cognitive_reflections(user_id,instance_id,reflection_id),
    FOREIGN KEY(user_id,instance_id,request_id,event_id,reflection_id)
        REFERENCES operational_admin_approvals(user_id,instance_id,request_id,event_id,target_id)
        DEFERRABLE INITIALLY DEFERRED
);

-- Dismiss the estimate, not the historical report or simulated mood.
ALTER TABLE emotion_appraisals ADD UNIQUE(user_id,instance_id,appraisal_id);
CREATE TABLE emotion_admin_dismissals (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    appraisal_id uuid NOT NULL,
    request_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,appraisal_id),
    FOREIGN KEY(user_id,instance_id,appraisal_id)
        REFERENCES emotion_appraisals(user_id,instance_id,appraisal_id),
    FOREIGN KEY(user_id,instance_id,request_id,event_id,appraisal_id)
        REFERENCES operational_admin_approvals(user_id,instance_id,request_id,event_id,target_id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE CONSTRAINT TRIGGER historical_recall_affect_dismissal
    AFTER INSERT OR UPDATE OR DELETE ON emotion_admin_dismissals
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION bump_historical_recall_revision();
CREATE FUNCTION protect_private_admin_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'committed private-state approval provenance is immutable';
END $$;
CREATE TRIGGER immutable_cognitive_admin_rejection BEFORE UPDATE OR DELETE ON cognitive_admin_rejections
    FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();
CREATE TRIGGER immutable_emotion_admin_dismissal BEFORE UPDATE OR DELETE ON emotion_admin_dismissals
    FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();

-- A pending erasure request is not an erasure certificate. A separate
-- retention owner must eventually resolve all copies and dependencies.
CREATE TABLE memory_erasure_requests (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    memory_id uuid NOT NULL,
    requested_version bigint NOT NULL CHECK(requested_version>=1),
    request_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    status text NOT NULL DEFAULT 'PENDING_RETENTION_REVIEW'
        CHECK(status='PENDING_RETENTION_REVIEW'),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,memory_id),
    FOREIGN KEY(memory_id,user_id,instance_id)
        REFERENCES memory_records(memory_id,user_id,instance_id),
    FOREIGN KEY(user_id,instance_id,request_id,event_id,memory_id)
        REFERENCES operational_admin_approvals(user_id,instance_id,request_id,event_id,target_id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE TRIGGER immutable_memory_erasure_request BEFORE UPDATE OR DELETE ON memory_erasure_requests
    FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();
