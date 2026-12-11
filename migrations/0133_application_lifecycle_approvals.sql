-- Authenticated explicit lifecycle commands. The source session remains
-- generation-bound; a successor is a distinct, expiring credential.
CREATE TABLE application_lifecycle_approvals (
    session_id uuid NOT NULL,
    request_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    selection_generation bigint NOT NULL CHECK(selection_generation BETWEEN 1 AND 9223372036854775806),
    action text NOT NULL CHECK(action IN ('SWITCH','DEPART','RETURN')),
    target_instance_id uuid NOT NULL,
    target_conversation_id uuid,
    expected_presence_revision bigint NOT NULL CHECK(expected_presence_revision BETWEEN 0 AND 9223372036854775806),
    expected_mode text NOT NULL CHECK(expected_mode IN ('FOREGROUND','BACKGROUND')),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL CHECK(expires_at>created_at),
    approved_at timestamptz,
    event_id uuid UNIQUE,
    result_generation bigint,
    result_mode text,
    result_presence_revision bigint,
    result_background_epoch bigint,
    successor_session_id uuid UNIQUE,
    successor_conversation_id uuid,
    successor_expires_at timestamptz,
    PRIMARY KEY(session_id,request_id),
    FOREIGN KEY(session_id,user_id,instance_id,conversation_id,selection_generation)
        REFERENCES application_sessions(session_id,user_id,instance_id,conversation_id,selection_generation),
    FOREIGN KEY(user_id,target_instance_id) REFERENCES persona_instances(user_id,id),
    FOREIGN KEY(event_id,user_id,target_instance_id) REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(successor_session_id,user_id,target_instance_id,successor_conversation_id,result_generation)
        REFERENCES application_sessions(session_id,user_id,instance_id,conversation_id,selection_generation),
    CHECK((action='SWITCH' AND target_instance_id<>instance_id)
        OR (action<>'SWITCH' AND target_instance_id=instance_id AND target_conversation_id IS NULL)),
    CHECK((action<>'DEPART' OR expected_mode='FOREGROUND') AND
          (action<>'RETURN' OR expected_mode='BACKGROUND')),
    CHECK((approved_at IS NULL AND event_id IS NULL AND result_generation IS NULL
           AND result_mode IS NULL AND result_presence_revision IS NULL AND result_background_epoch IS NULL
           AND successor_session_id IS NULL AND successor_conversation_id IS NULL AND successor_expires_at IS NULL)
        OR (approved_at IS NOT NULL AND approved_at>=created_at AND approved_at<expires_at
            AND event_id IS NOT NULL AND result_generation IS NOT NULL
            AND result_generation=selection_generation+CASE WHEN action='SWITCH' THEN 1 ELSE 0 END
            AND result_mode IS NOT NULL AND result_mode=CASE WHEN action='DEPART' THEN 'BACKGROUND' ELSE 'FOREGROUND' END
            AND result_presence_revision IS NOT NULL AND result_presence_revision=expected_presence_revision+1
            AND result_background_epoch IS NOT NULL AND result_background_epoch>=0
            AND ((action='SWITCH' AND successor_session_id IS NOT NULL AND successor_conversation_id IS NOT NULL
                  AND successor_expires_at IS NOT NULL AND successor_expires_at>approved_at
                  AND (target_conversation_id IS NULL OR successor_conversation_id=target_conversation_id))
              OR (action<>'SWITCH' AND successor_session_id IS NULL AND successor_conversation_id IS NULL
                  AND successor_expires_at IS NULL))))
);
CREATE FUNCTION guard_application_lifecycle_approval() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        IF OLD.approved_at IS NULL AND OLD.expires_at<=clock_timestamp()
           AND EXISTS(SELECT 1 FROM application_sessions s WHERE s.session_id=OLD.session_id
               AND (s.revoked_at IS NOT NULL OR s.expires_at<=clock_timestamp())) THEN
            RETURN OLD;
        END IF;
        RAISE EXCEPTION 'lifecycle approval history is immutable';
    END IF;
    IF OLD.approved_at IS NOT NULL OR NEW.approved_at IS NULL
       OR (to_jsonb(OLD)-ARRAY['approved_at','event_id','result_generation','result_mode','result_presence_revision',
           'result_background_epoch','successor_session_id','successor_conversation_id','successor_expires_at'])
          IS DISTINCT FROM
          (to_jsonb(NEW)-ARRAY['approved_at','event_id','result_generation','result_mode','result_presence_revision',
           'result_background_epoch','successor_session_id','successor_conversation_id','successor_expires_at']) THEN
        RAISE EXCEPTION 'lifecycle approval identity is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_application_lifecycle_approval BEFORE UPDATE OR DELETE
    ON application_lifecycle_approvals FOR EACH ROW EXECUTE FUNCTION guard_application_lifecycle_approval();
CREATE INDEX application_lifecycle_approval_expiry_idx ON application_lifecycle_approvals(expires_at,session_id)
    WHERE approved_at IS NULL;

-- Minimal attributed denials, separate from the rolled-back owner transaction.
CREATE TABLE application_lifecycle_denials (
    denial_id uuid PRIMARY KEY,
    session_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    selection_generation bigint NOT NULL,
    action text NOT NULL CHECK(action IN ('lifecycle_list','lifecycle_preview','lifecycle_approve','lifecycle_receipt')),
    request_id uuid,
    reason text NOT NULL CHECK(reason IN ('NOT_AUTHORIZED','CONFLICT')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(session_id,user_id,instance_id,conversation_id,selection_generation)
        REFERENCES application_sessions(session_id,user_id,instance_id,conversation_id,selection_generation)
);
CREATE INDEX application_lifecycle_denial_scope_idx ON application_lifecycle_denials(user_id,instance_id,recorded_at);
