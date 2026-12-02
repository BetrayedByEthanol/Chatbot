-- P3-F1.2c.1: immutable, source-qualified Goal assessments.
-- This migration does not change Goal lifecycle or execution authority.
ALTER TABLE goal_evidence ADD CONSTRAINT goal_evidence_scoped_id_uq
    UNIQUE(evidence_id,goal_id,user_id,instance_id);

CREATE TABLE goal_outcome_assessments (
    assessment_id uuid PRIMARY KEY,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=2),
    window_start_at timestamptz NOT NULL,
    window_end_at timestamptz NOT NULL,
    disposition text NOT NULL CHECK(disposition IN ('MET','NOT_MET','UNKNOWN')),
    basis text NOT NULL CHECK(basis IN ('USER_REPORTS','VERIFIED_AGENT_TASK','INSUFFICIENT_EVIDENCE')),
    objective_sha256 text NOT NULL CHECK(objective_sha256 ~ '^[0-9a-f]{64}$'),
    criterion_sha256 text NOT NULL CHECK(criterion_sha256 ~ '^[0-9a-f]{64}$'),
    task_id uuid,
    completion_id uuid,
    previous_assessment_id uuid,
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(goal_id,goal_version),
    UNIQUE(assessment_id,goal_id,user_id,instance_id),
    UNIQUE(assessment_id,goal_id,user_id,instance_id,window_start_at,window_end_at),
    UNIQUE(previous_assessment_id),
    CHECK(window_start_at<window_end_at AND window_end_at<=recorded_at),
    CHECK(source_turn_id<>approval_turn_id),
    CHECK((basis='VERIFIED_AGENT_TASK' AND disposition='MET'
               AND task_id IS NOT NULL AND completion_id IS NOT NULL)
          OR (basis='USER_REPORTS' AND disposition IN ('MET','NOT_MET')
               AND task_id IS NULL AND completion_id IS NULL)
          OR (basis='INSUFFICIENT_EVIDENCE' AND disposition='UNKNOWN'
               AND task_id IS NULL AND completion_id IS NULL)),
    CHECK(previous_assessment_id IS NULL OR previous_assessment_id<>assessment_id),
    FOREIGN KEY(goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(task_id,goal_id,user_id,instance_id)
        REFERENCES goal_tasks(task_id,goal_id,user_id,instance_id),
    FOREIGN KEY(completion_id,task_id,user_id,instance_id)
        REFERENCES task_agent_completions(completion_id,task_id,user_id,instance_id),
    FOREIGN KEY(previous_assessment_id,goal_id,user_id,instance_id,window_start_at,window_end_at)
        REFERENCES goal_outcome_assessments(assessment_id,goal_id,user_id,instance_id,window_start_at,window_end_at),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE UNIQUE INDEX goal_assessment_first_window_uq ON goal_outcome_assessments
    (goal_id,window_start_at,window_end_at) WHERE previous_assessment_id IS NULL;
CREATE INDEX goal_assessment_window_idx ON goal_outcome_assessments
    (user_id,instance_id,goal_id,window_start_at,window_end_at,goal_version DESC);
CREATE TRIGGER immutable_goal_outcome_assessment
    BEFORE UPDATE OR DELETE ON goal_outcome_assessments
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();

CREATE TABLE goal_outcome_report_pins (
    assessment_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    evidence_id uuid NOT NULL,
    PRIMARY KEY(assessment_id,evidence_id),
    FOREIGN KEY(assessment_id,goal_id,user_id,instance_id)
        REFERENCES goal_outcome_assessments(assessment_id,goal_id,user_id,instance_id),
    FOREIGN KEY(evidence_id,goal_id,user_id,instance_id)
        REFERENCES goal_evidence(evidence_id,goal_id,user_id,instance_id)
);
CREATE TRIGGER immutable_goal_outcome_report_pin
    BEFORE UPDATE OR DELETE ON goal_outcome_report_pins
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();
