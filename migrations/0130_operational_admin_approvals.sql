-- Scoped application cancellation approvals; no execution grant or synthetic turn.
CREATE TABLE operational_admin_approvals (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    request_id uuid NOT NULL,
    session_id uuid NOT NULL,
    session_conversation_id uuid NOT NULL,
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    action text NOT NULL CHECK(action IN ('CANCEL_TASK','CANCEL_OPERATION')),
    target_id uuid NOT NULL,
    expected_version bigint NOT NULL CHECK(expected_version BETWEEN 0 AND 9223372036854775806),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    approved_at timestamptz,
    result_version bigint,
    result_status text,
    event_id uuid UNIQUE,
    PRIMARY KEY(user_id,instance_id,request_id),
    CHECK(expires_at>created_at),
    CHECK(action<>'CANCEL_TASK' OR expected_version>=1),
    CHECK((approved_at IS NULL AND result_version IS NULL AND result_status IS NULL AND event_id IS NULL)
        OR (approved_at IS NOT NULL AND result_version IS NOT NULL AND result_version=expected_version+1
            AND result_status IS NOT NULL AND result_status IN ('CANCELLED','CANCEL_REQUESTED','OUTCOME_UNKNOWN')
            AND (action<>'CANCEL_TASK' OR result_status='CANCELLED')
            AND event_id IS NOT NULL AND approved_at>=created_at AND approved_at<expires_at)),
    FOREIGN KEY(session_id,user_id,instance_id,session_conversation_id,selection_generation)
        REFERENCES application_sessions(session_id,user_id,instance_id,conversation_id,selection_generation),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE FUNCTION guard_operational_admin_approval() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        IF OLD.approved_at IS NULL AND OLD.expires_at<=clock_timestamp()
           AND EXISTS(SELECT 1 FROM application_sessions s WHERE s.session_id=OLD.session_id
                      AND (s.revoked_at IS NOT NULL OR s.expires_at<=clock_timestamp())) THEN
            RETURN OLD;
        END IF;
        RAISE EXCEPTION 'operational approval history is immutable';
    END IF;
    IF OLD.approved_at IS NOT NULL OR NEW.approved_at IS NULL
       OR (to_jsonb(OLD)-ARRAY['approved_at','result_version','result_status','event_id'])
          IS DISTINCT FROM
          (to_jsonb(NEW)-ARRAY['approved_at','result_version','result_status','event_id']) THEN
        RAISE EXCEPTION 'operational approval identity is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_operational_admin_approval BEFORE UPDATE OR DELETE
    ON operational_admin_approvals FOR EACH ROW EXECUTE FUNCTION guard_operational_admin_approval();
CREATE INDEX operational_admin_expiry_idx ON operational_admin_approvals(user_id,instance_id,expires_at,request_id)
    WHERE approved_at IS NULL;
CREATE TABLE operational_admin_denials (
    denial_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    session_id uuid NOT NULL,
    session_conversation_id uuid NOT NULL,
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    action text NOT NULL CHECK(action IN ('operational_admin_preview','operational_admin_approve',
        'operational_admin_receipt','operational_admin_health','operational_admin_read')),
    request_id uuid,
    reason text NOT NULL CHECK(reason IN ('NOT_AUTHORIZED','CONFLICT','INELIGIBLE')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(session_id,user_id,instance_id,session_conversation_id,selection_generation)
        REFERENCES application_sessions(session_id,user_id,instance_id,conversation_id,selection_generation)
);
CREATE INDEX operational_admin_denials_scope_idx ON operational_admin_denials(user_id,instance_id,recorded_at);
