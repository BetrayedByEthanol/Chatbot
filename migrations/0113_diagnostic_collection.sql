-- P3.5-F1b: opt-in, short-lived, metadata-only collection across producers.
-- A dedicated scope row serializes collector maintenance, never persona work.
CREATE TABLE diagnostic_collection_scopes (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    PRIMARY KEY(user_id,instance_id),
    FOREIGN KEY(user_id,instance_id) REFERENCES persona_instances(user_id,id)
);
CREATE TABLE collected_diagnostics (
    record_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    trace_id uuid NOT NULL,
    recorded_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    severity smallint NOT NULL CHECK (severity IN (5,10,20,30,40)),
    domain text NOT NULL CHECK (domain IN
      ('APPLICATION','CONVERSATION','MEMORY','COGNITION','EMOTION','RELATIONSHIP',
       'GOAL','PROCEDURE','EXECUTION','MODEL','TOOL','RUNTIME','COMMUNICATION')),
    code text NOT NULL CHECK (code IN
      ('SESSION_AUTHENTICATED','CONSENT_GRANTED','CONSENT_REVOKED','STATUS_READ',
       'TURN_ADMITTED','TURN_VALIDATED','RESPONSE_OFFERED','PRESENCE_RECORDED',
       'DELIVERY_ACKNOWLEDGED','REQUEST_FAILED','DECISION','OPERATION_ADMITTED',
       'OPERATION_FINISHED','INFERENCE_FINISHED')),
    outcome text NOT NULL CHECK (outcome IN ('SUCCESS','REJECTED','DEFERRED','FAILED')),
    reason text NOT NULL CHECK (reason IN
      ('COMPLETED','REPLAYED','NOT_AUTHORIZED','STALE_EVIDENCE','STALE','CONFLICT',
       'MODEL_UNAVAILABLE','INVALID_REQUEST','INTERNAL_ERROR','BUDGET','NOT_REQUIRED','UNKNOWN')),
    turn_id uuid,
    response_id uuid,
    event_id uuid,
    operation_id uuid,
    profile_id uuid,
    profile_revision bigint CHECK (profile_revision IS NULL OR (profile_revision>=1 AND profile_id IS NOT NULL)),
    FOREIGN KEY(user_id,instance_id) REFERENCES diagnostic_collection_scopes(user_id,instance_id),
    CHECK(expires_at>recorded_at AND expires_at<=recorded_at+interval '15 minutes')
);
CREATE INDEX collected_diagnostics_scope_time_idx
    ON collected_diagnostics(user_id,instance_id,recorded_at DESC,record_id DESC);
CREATE INDEX collected_diagnostics_expiry_idx
    ON collected_diagnostics(user_id,expires_at,record_id);
