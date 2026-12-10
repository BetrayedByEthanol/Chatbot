-- Authenticated denied attempts retain bounded metadata, never input or token.
CREATE TABLE goal_admin_denials (
    denial_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    session_id uuid NOT NULL,
    session_conversation_id uuid NOT NULL,
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    action text NOT NULL CHECK(action IN ('goal_admin_preview','goal_admin_approve',
        'goal_admin_receipt','goal_admin_list','goal_admin_read','goal_admin_arbitrations')),
    request_id uuid,
    reason text NOT NULL CHECK(reason IN ('NOT_AUTHORIZED','STALE_SELECTION','VERSION_CONFLICT','IDEMPOTENCY_CONFLICT')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(session_id,user_id,instance_id,session_conversation_id,selection_generation)
        REFERENCES application_sessions(session_id,user_id,instance_id,conversation_id,selection_generation)
);
CREATE INDEX goal_admin_denials_scope_idx ON goal_admin_denials(user_id,instance_id,recorded_at);
CREATE INDEX goal_admin_pending_expiry_idx ON goal_admin_approvals(user_id,instance_id,expires_at,request_id)
    WHERE approved_at IS NULL;

-- Only expired pending rows from irreversibly dead sessions can be purged.
-- Reusing a purged request in a new session cannot replay its old digest.
CREATE OR REPLACE FUNCTION guard_goal_admin_approval() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        IF OLD.approved_at IS NULL AND OLD.expires_at<=clock_timestamp()
           AND EXISTS (SELECT 1 FROM application_sessions s
                       WHERE s.session_id=OLD.session_id
                         AND (s.revoked_at IS NOT NULL OR s.expires_at<=clock_timestamp())) THEN
            RETURN OLD;
        END IF;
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
