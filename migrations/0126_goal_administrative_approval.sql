-- Authenticated application approval, not a synthetic Conversation source.
-- Pending previews are inert; only the Goal owner may commit a result.
CREATE TABLE goal_admin_approvals (
    request_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    session_id uuid NOT NULL,
    session_conversation_id uuid NOT NULL,
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    goal_id uuid NOT NULL,
    action text NOT NULL CHECK(action IN ('CREATE_GOAL','SET_STATUS')),
    command jsonb NOT NULL CHECK(jsonb_typeof(command)='object' AND octet_length(command::text)<=16384),
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    approved_at timestamptz,
    result_version bigint CHECK(result_version>=1),
    event_id uuid,
    PRIMARY KEY(user_id,instance_id,request_id),
    UNIQUE(event_id),
    UNIQUE(user_id,instance_id,request_id,goal_id,event_id),
    CHECK(expires_at>created_at),
    CHECK((approved_at IS NULL AND result_version IS NULL AND event_id IS NULL)
       OR (approved_at IS NOT NULL AND result_version IS NOT NULL AND event_id IS NOT NULL
           AND approved_at>=created_at AND approved_at<expires_at)),
    FOREIGN KEY(session_id,user_id,instance_id,session_conversation_id,selection_generation)
        REFERENCES application_sessions(session_id,user_id,instance_id,conversation_id,selection_generation),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
ALTER TABLE goal_records
    ALTER COLUMN source_conversation_id DROP NOT NULL,
    ALTER COLUMN source_turn_id DROP NOT NULL,
    ALTER COLUMN source_quote DROP NOT NULL,
    ADD COLUMN admin_approval_id uuid,
    ADD CONSTRAINT goal_origin_exact_source CHECK (
        (admin_approval_id IS NULL AND source_conversation_id IS NOT NULL
         AND source_turn_id IS NOT NULL AND source_quote IS NOT NULL)
        OR (admin_approval_id IS NOT NULL AND creation_authority='USER_APPROVED'
         AND source_conversation_id IS NULL AND source_turn_id IS NULL AND source_quote IS NULL)),
    ADD FOREIGN KEY(user_id,instance_id,admin_approval_id,goal_id,created_event_id)
        REFERENCES goal_admin_approvals(user_id,instance_id,request_id,goal_id,event_id)
        DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE goal_status_revisions
    ALTER COLUMN source_conversation_id DROP NOT NULL,
    ALTER COLUMN source_turn_id DROP NOT NULL,
    ALTER COLUMN source_quote DROP NOT NULL,
    ADD COLUMN admin_approval_id uuid,
    ADD CONSTRAINT goal_status_exact_source CHECK (
        (admin_approval_id IS NULL AND source_conversation_id IS NOT NULL
         AND source_turn_id IS NOT NULL AND source_quote IS NOT NULL)
        OR (admin_approval_id IS NOT NULL AND source_conversation_id IS NULL
         AND source_turn_id IS NULL AND source_quote IS NULL)),
    ADD FOREIGN KEY(user_id,instance_id,admin_approval_id,goal_id,event_id)
        REFERENCES goal_admin_approvals(user_id,instance_id,request_id,goal_id,event_id)
        DEFERRABLE INITIALLY DEFERRED;
-- Approval content is append-only; only one pending -> committed transition.
CREATE FUNCTION guard_goal_admin_approval() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'goal approval history is immutable';
    END IF;
    IF OLD.approved_at IS NOT NULL OR NEW.approved_at IS NULL
       OR (to_jsonb(OLD)-ARRAY['approved_at','result_version','event_id'])
          IS DISTINCT FROM
          (to_jsonb(NEW)-ARRAY['approved_at','result_version','event_id']) THEN
        RAISE EXCEPTION 'goal approval identity is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER immutable_goal_admin_approval BEFORE UPDATE OR DELETE
    ON goal_admin_approvals FOR EACH ROW EXECUTE FUNCTION guard_goal_admin_approval();
