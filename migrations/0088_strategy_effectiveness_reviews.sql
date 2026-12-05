-- P3-F3.1: scoped, immutable observations of a selected strategy interval.
-- Neither review nor recommendation changes the Goal/strategy or grants work.
ALTER TABLE goal_strategy_selections ADD CONSTRAINT strategy_selection_scoped_id_uq
    UNIQUE(selection_id,strategy_id,goal_id,user_id,instance_id);

CREATE TABLE goal_strategy_effectiveness_reviews (
    review_id uuid PRIMARY KEY,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    selection_id uuid NOT NULL,
    strategy_id uuid NOT NULL,
    reviewed_goal_version bigint NOT NULL CHECK(reviewed_goal_version>=2),
    window_start_at timestamptz NOT NULL,
    window_end_at timestamptz NOT NULL,
    outcome_assessment_id uuid NOT NULL,
    feedback text NOT NULL CHECK(feedback IN (
        'NOT_REPORTED','HELPFUL','MIXED','UNHELPFUL','DISCOMFORT')),
    barrier text NOT NULL CHECK(barrier IN (
        'UNKNOWN','NONE','IMPLEMENTATION_BARRIER','CONTEXT_CONSTRAINT',
        'PREFERENCE_MISMATCH','METHOD_LIMITATION','ADVERSE_EXPERIENCE')),
    previous_review_id uuid UNIQUE,
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(review_id,selection_id,goal_id,user_id,instance_id,window_start_at,window_end_at),
    CHECK(window_start_at<window_end_at AND window_end_at<=recorded_at),
    CHECK(source_turn_id<>approval_turn_id),
    CHECK(previous_review_id IS NULL OR previous_review_id<>review_id),
    CHECK(feedback<>'NOT_REPORTED' OR barrier='UNKNOWN'),
    CHECK(feedback<>'HELPFUL' OR barrier IN ('NONE','UNKNOWN')),
    CHECK(feedback NOT IN ('MIXED','UNHELPFUL','DISCOMFORT') OR barrier<>'NONE'),
    FOREIGN KEY(selection_id,strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_strategy_selections(selection_id,strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(outcome_assessment_id,goal_id,user_id,instance_id,window_start_at,window_end_at)
        REFERENCES goal_outcome_assessments(assessment_id,goal_id,user_id,instance_id,window_start_at,window_end_at),
    FOREIGN KEY(previous_review_id,selection_id,goal_id,user_id,instance_id,window_start_at,window_end_at)
        REFERENCES goal_strategy_effectiveness_reviews(review_id,selection_id,goal_id,user_id,instance_id,window_start_at,window_end_at),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE UNIQUE INDEX strategy_review_first_window_uq ON goal_strategy_effectiveness_reviews
    (selection_id,window_start_at,window_end_at) WHERE previous_review_id IS NULL;
CREATE INDEX strategy_review_history_idx ON goal_strategy_effectiveness_reviews
    (user_id,instance_id,goal_id,window_end_at DESC,recorded_at DESC);
CREATE INDEX strategy_review_episode_idx ON goal_strategy_effectiveness_reviews
    (selection_id,window_start_at,window_end_at);
CREATE TRIGGER immutable_strategy_effectiveness_review
    BEFORE UPDATE OR DELETE ON goal_strategy_effectiveness_reviews
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();
