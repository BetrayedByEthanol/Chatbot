-- P3-F4.1b: one explicitly reviewed terminal USER optional step.
ALTER TABLE procedure_runs ADD COLUMN runtime_optional_step_id text;
ALTER TABLE procedure_run_steps DROP CONSTRAINT procedure_run_steps_status_check;
ALTER TABLE procedure_run_steps ADD CONSTRAINT procedure_run_steps_status_check
    CHECK(status IN ('NOT_STARTED','INSTRUCTED','ATTEMPTED','USER_REPORTED_DONE',
        'USER_CONFIRMED','FAILED','BLOCKED','NEEDS_REVIEW','VERIFIED','OUTCOME_UNKNOWN',
        'AWAITING_DECISION','SKIPPED'));
ALTER TABLE procedure_run_steps ADD CONSTRAINT runtime_branch_user_step_check
    CHECK(status NOT IN ('AWAITING_DECISION','SKIPPED') OR
          (executor='USER' AND last_step_event_id IS NULL));
ALTER TABLE procedure_runs ADD CONSTRAINT runtime_optional_step_fk
    FOREIGN KEY(run_id,runtime_optional_step_id,user_id,instance_id)
    REFERENCES procedure_run_steps(run_id,step_id,user_id,instance_id)
    DEFERRABLE INITIALLY DEFERRED;
CREATE FUNCTION protect_runtime_optional_pin() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.runtime_optional_step_id IS DISTINCT FROM OLD.runtime_optional_step_id THEN
        RAISE EXCEPTION 'runtime optional step pin is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_runtime_optional_pin BEFORE UPDATE ON procedure_runs
    FOR EACH ROW EXECUTE FUNCTION protect_runtime_optional_pin();

CREATE TABLE procedure_runtime_branch_decisions (
    decision_id uuid PRIMARY KEY,
    run_id uuid NOT NULL,
    step_id text NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    revision bigint NOT NULL CHECK(revision>=1),
    run_version bigint NOT NULL CHECK(run_version>=2),
    decision text NOT NULL CHECK(decision IN ('INCLUDE','SKIP')),
    reason text NOT NULL CHECK(char_length(reason) BETWEEN 10 AND 800),
    prefix_step_events jsonb NOT NULL CHECK(jsonb_typeof(prefix_step_events)='object'),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(run_id,revision),
    UNIQUE(run_id,run_version),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(run_id,step_id,user_id,instance_id)
        REFERENCES procedure_run_steps(run_id,step_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_runtime_branch_decisions BEFORE UPDATE OR DELETE
    ON procedure_runtime_branch_decisions
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_run_history_mutation();

-- Base evidence stays available for repair of the prefix even when a
-- previously accepted branch observation needs a new review.
CREATE FUNCTION workflow_run_base_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_runs r
        WHERE r.run_id=rid AND r.user_id=uid AND r.instance_id=iid
          AND workflow_source_current(uid,iid,r.source_conversation_id,r.source_turn_id,r.approval_turn_id)
          AND (r.variant_id IS NULL OR workflow_variant_current(uid,iid,r.variant_id,r.variant_revision))
          AND (r.task_id IS NULL OR workflow_task_plan_current(uid,iid,r.task_id))
          AND NOT EXISTS (
              SELECT 1 FROM procedure_run_steps s
              WHERE s.run_id=r.run_id AND s.user_id=uid AND s.instance_id=iid
                AND s.status NOT IN ('NOT_STARTED','NEEDS_REVIEW')
                AND NOT (s.status IN ('AWAITING_DECISION','SKIPPED')
                         AND s.step_id IS NOT DISTINCT FROM r.runtime_optional_step_id)
                AND NOT workflow_step_event_current(uid,iid,s.last_step_event_id))
    )
$$;

CREATE FUNCTION workflow_runtime_branch_state(uid uuid,iid uuid,rid uuid)
RETURNS text LANGUAGE sql AS $$
    SELECT COALESCE((
        SELECT CASE
            WHEN r.runtime_optional_step_id IS NULL THEN 'NONE'
            WHEN s.step_id IS NULL OR s.executor<>'USER' THEN 'REASSESSMENT_REQUIRED'
            WHEN d.decision_id IS NULL THEN
                CASE WHEN s.status='AWAITING_DECISION' THEN 'PENDING'
                     ELSE 'REASSESSMENT_REQUIRED' END
            WHEN d.step_id<>s.step_id OR d.run_version>r.version
                 OR NOT workflow_source_current(uid,iid,d.source_conversation_id,d.source_turn_id,d.approval_turn_id)
                 OR NOT EXISTS (
                    SELECT 1 FROM events e WHERE e.event_id=d.event_id
                      AND e.user_id=uid AND e.instance_id=iid
                      AND e.event_type='procedure.run.branch.decided.v1'
                      AND e.trust_level='AUTHENTICATED_USER'
                      AND e.payload->>'run_id'=r.run_id::text
                      AND e.payload->>'step_id'=d.step_id
                      AND e.payload->>'decision_id'=d.decision_id::text
                      AND e.payload->>'decision'=d.decision
                      AND e.payload->>'revision'=d.revision::text
                      AND e.payload->>'run_version'=d.run_version::text
                      AND e.payload->>'source_turn_id'=d.source_turn_id::text
                      AND e.payload->>'approval_turn_id'=d.approval_turn_id::text
                      AND e.payload->'prefix_step_events'=d.prefix_step_events)
                 OR EXISTS (
                    SELECT 1 FROM procedure_run_steps p WHERE p.run_id=r.run_id
                      AND p.user_id=uid AND p.instance_id=iid AND p.step_id<>s.step_id
                      AND (p.status<>'USER_CONFIRMED' OR p.last_step_event_id IS NULL
                           OR NOT workflow_step_event_current(uid,iid,p.last_step_event_id)))
                 OR d.prefix_step_events IS DISTINCT FROM (
                    SELECT COALESCE(jsonb_object_agg(p.step_id,p.last_step_event_id::text),'{}'::jsonb)
                    FROM procedure_run_steps p WHERE p.run_id=r.run_id
                      AND p.user_id=uid AND p.instance_id=iid AND p.step_id<>s.step_id)
                 OR (d.decision='SKIP' AND s.status<>'SKIPPED')
                 OR (d.decision='INCLUDE' AND s.status IN ('AWAITING_DECISION','SKIPPED'))
            THEN 'REASSESSMENT_REQUIRED'
            ELSE d.decision END
        FROM procedure_runs r
        LEFT JOIN procedure_run_steps s ON s.run_id=r.run_id AND s.step_id=r.runtime_optional_step_id
            AND s.user_id=uid AND s.instance_id=iid
        LEFT JOIN LATERAL (
            SELECT * FROM procedure_runtime_branch_decisions d
            WHERE d.run_id=r.run_id AND d.user_id=uid AND d.instance_id=iid
            ORDER BY revision DESC LIMIT 1
        ) d ON true
        WHERE r.run_id=rid AND r.user_id=uid AND r.instance_id=iid
    ),'REASSESSMENT_REQUIRED')
$$;

CREATE OR REPLACE FUNCTION workflow_run_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT workflow_run_base_current(uid,iid,rid)
       AND workflow_runtime_branch_state(uid,iid,rid)<>'REASSESSMENT_REQUIRED'
$$;

-- Preserve existing evaluation provenance, adding exact runtime decision lineage.
CREATE OR REPLACE FUNCTION workflow_evaluation_current(uid uuid,iid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_run_evaluations e
        JOIN procedure_runs r ON r.run_id=e.run_id AND r.user_id=e.user_id AND r.instance_id=e.instance_id
        WHERE e.evaluation_id=eid AND e.user_id=uid AND e.instance_id=iid
          AND workflow_source_current(uid,iid,e.source_conversation_id,e.source_turn_id,NULL)
          AND workflow_source_current(uid,iid,r.source_conversation_id,r.source_turn_id,r.approval_turn_id)
          -- A runtime decision is separate from step success evidence.
          -- A later revision cannot silently replace the path evaluated.
          AND (r.runtime_optional_step_id IS NULL OR (
              workflow_runtime_branch_state(uid,iid,r.run_id)<>'REASSESSMENT_REQUIRED'
              AND NOT EXISTS (
                  SELECT 1 FROM procedure_runtime_branch_decisions d
                  WHERE d.run_id=r.run_id AND d.user_id=uid AND d.instance_id=iid
                    AND d.run_version>e.run_version)))
          AND NOT EXISTS (
              SELECT 1 FROM procedure_run_evaluations later
              WHERE later.run_id=e.run_id AND later.user_id=uid AND later.instance_id=iid
                AND later.evaluation_revision>e.evaluation_revision)
          AND NOT EXISTS (
              SELECT 1 FROM procedure_evaluation_step_evidence s
              WHERE s.evaluation_id=e.evaluation_id AND s.user_id=uid AND s.instance_id=iid
                AND NOT workflow_step_event_current(uid,iid,s.step_event_id))
          AND NOT EXISTS (
              SELECT 1 FROM (
                  SELECT DISTINCT ON (s.step_id) s.step_event_id,s.new_status
                  FROM procedure_run_step_events s
                  WHERE s.run_id=e.run_id AND s.user_id=uid AND s.instance_id=iid
                    AND s.run_version<=e.run_version
                  ORDER BY s.step_id,s.step_version DESC
              ) heads WHERE heads.new_status NOT IN ('NOT_STARTED','NEEDS_REVIEW')
                AND NOT workflow_step_event_current(uid,iid,heads.step_event_id))
    )
$$;
