-- P3-F7.5c: local context review of Task-derived research, never a tool grant.
CREATE TABLE goal_research_suitability_reviews (
    review_id uuid PRIMARY KEY,
    strategy_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=1),
    review_revision bigint NOT NULL CHECK(review_revision>=1),
    previous_review_id uuid,
    snapshot text NOT NULL CHECK(char_length(snapshot) BETWEEN 2 AND 16000),
    snapshot_sha256 text NOT NULL CHECK(snapshot_sha256=encode(sha256(convert_to(snapshot,'UTF8')),'hex')),
    notes text NOT NULL CHECK(char_length(notes) BETWEEN 2 AND 5000),
    notes_sha256 text NOT NULL CHECK(notes_sha256=encode(sha256(convert_to(notes,'UTF8')),'hex')),
    decision text NOT NULL CHECK(decision IN ('CONSIDER','DEFER','REJECT')),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(strategy_id,review_revision),
    UNIQUE(review_id,strategy_id,goal_id,user_id,instance_id),
    CHECK((review_revision=1)=(previous_review_id IS NULL)),
    CHECK(previous_review_id IS DISTINCT FROM review_id),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_strategy_research(strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(previous_review_id,strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_research_suitability_reviews(review_id,strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_research_suitability_review
    BEFORE UPDATE OR DELETE ON goal_research_suitability_reviews
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();
