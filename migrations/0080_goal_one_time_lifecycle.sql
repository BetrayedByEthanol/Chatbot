-- P3-F1.2c.2: explicitly approved one-time lifecycle, never inferred
-- from Task counts or a historical free-text goal. Existing goals remain
-- unclassified; existing receipts, approvals and assessments are untouched.
ALTER TABLE goal_records ADD COLUMN one_time_declaration_event_id uuid;
ALTER TABLE goal_records ADD CONSTRAINT goal_one_time_declaration_event_fk
    FOREIGN KEY(one_time_declaration_event_id,user_id,instance_id)
    REFERENCES events(event_id,user_id,instance_id);
ALTER TABLE goal_records DROP CONSTRAINT goal_records_status_check;
ALTER TABLE goal_records ADD CONSTRAINT goal_records_status_check
    CHECK(status IN ('ACTIVE','PAUSED','ABANDONED','ACHIEVED'));
ALTER TABLE goal_records ADD CONSTRAINT goal_achieved_requires_declaration
    CHECK(status<>'ACHIEVED' OR one_time_declaration_event_id IS NOT NULL);

CREATE TABLE goal_achievement_closures (
    closure_id uuid PRIMARY KEY,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=2),
    assessment_id uuid NOT NULL,
    declaration_event_id uuid NOT NULL,
    old_status text NOT NULL CHECK(old_status IN ('ACTIVE','PAUSED')),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(goal_id,goal_version),
    UNIQUE(closure_id,goal_id,user_id,instance_id),
    UNIQUE(assessment_id),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(assessment_id,goal_id,user_id,instance_id)
        REFERENCES goal_outcome_assessments(assessment_id,goal_id,user_id,instance_id),
    FOREIGN KEY(declaration_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX goal_achievement_closures_head_idx ON goal_achievement_closures
    (user_id,instance_id,goal_id,goal_version DESC);
CREATE TRIGGER immutable_goal_achievement_closure
    BEFORE UPDATE OR DELETE ON goal_achievement_closures
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();

CREATE TABLE goal_achievement_reopenings (
    reopening_id uuid PRIMARY KEY,
    closure_id uuid NOT NULL UNIQUE,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=3),
    reason text NOT NULL CHECK(char_length(reason) BETWEEN 10 AND 600),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(goal_id,goal_version),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(closure_id,goal_id,user_id,instance_id)
        REFERENCES goal_achievement_closures(closure_id,goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX goal_achievement_reopenings_head_idx ON goal_achievement_reopenings
    (user_id,instance_id,goal_id,goal_version DESC);
CREATE TRIGGER immutable_goal_achievement_reopening
    BEFORE UPDATE OR DELETE ON goal_achievement_reopenings
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();
