-- P3-F7.4b: immutable user-reported feedback awaiting separate review.
-- The draft has no effectiveness, adaptation or execution authority.
CREATE TABLE goal_strategy_feedback_drafts (
    source_turn_id uuid PRIMARY KEY,
    source_conversation_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    proposal_response_id uuid NOT NULL UNIQUE,
    source_at timestamptz NOT NULL,
    goal_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=2),
    selection_id uuid NOT NULL,
    strategy_id uuid NOT NULL,
    window_start_at timestamptz NOT NULL,
    window_end_at timestamptz NOT NULL,
    outcome_assessment_id uuid NOT NULL,
    previous_review_id uuid,
    feedback text NOT NULL CHECK(feedback IN ('HELPFUL','MIXED','UNHELPFUL','DISCOMFORT')),
    barrier text NOT NULL CHECK(barrier IN ('UNKNOWN','ADVERSE_EXPERIENCE')),
    event_id uuid NOT NULL UNIQUE,
    CHECK(window_start_at<window_end_at AND window_end_at<=source_at),
    CHECK((feedback='DISCOMFORT')=(barrier='ADVERSE_EXPERIENCE')),
    FOREIGN KEY(selection_id,strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_strategy_selections(selection_id,strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(outcome_assessment_id,goal_id,user_id,instance_id,window_start_at,window_end_at)
        REFERENCES goal_outcome_assessments(assessment_id,goal_id,user_id,instance_id,window_start_at,window_end_at),
    FOREIGN KEY(previous_review_id,selection_id,goal_id,user_id,instance_id,window_start_at,window_end_at)
        REFERENCES goal_strategy_effectiveness_reviews(review_id,selection_id,goal_id,user_id,instance_id,window_start_at,window_end_at),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(proposal_response_id,user_id,instance_id)
        REFERENCES conversation_responses(response_id,user_id,instance_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX strategy_feedback_draft_scope_idx ON goal_strategy_feedback_drafts
    (goal_id,user_id,instance_id,selection_id,window_start_at,window_end_at,source_at);
CREATE TRIGGER immutable_strategy_feedback_draft
    BEFORE UPDATE OR DELETE ON goal_strategy_feedback_drafts
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();
