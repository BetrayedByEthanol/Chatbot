-- P3-F6: explicit review of a bounded, derived personal experience snapshot.
-- Underlying Goal/Procedure records remain the only outcome authorities.
CREATE TABLE goal_learning_reviews (
    learning_id uuid PRIMARY KEY,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=1),
    strategy_id uuid NOT NULL,
    selection_id uuid NOT NULL,
    review_revision bigint NOT NULL CHECK(review_revision>=1),
    previous_learning_id uuid,
    snapshot text NOT NULL CHECK(char_length(snapshot) BETWEEN 2 AND 48000),
    snapshot_sha256 text NOT NULL CHECK(snapshot_sha256=encode(sha256(convert_to(snapshot,'UTF8')),'hex')),
    decision text NOT NULL CHECK(decision IN ('ACCEPT','REJECT')),
    recommendation text NOT NULL CHECK(recommendation IN (
        'REVIEW_ALTERNATIVES','DIAGNOSE_BARRIERS','REVIEW_PROCEDURES',
        'COLLECT_EVIDENCE','CONTINUE_OBSERVATION')),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(goal_id,review_revision),
    UNIQUE(learning_id,goal_id,user_id,instance_id),
    CHECK((review_revision=1)=(previous_learning_id IS NULL)),
    CHECK(source_turn_id<>approval_turn_id),
    CHECK(jsonb_typeof(snapshot::jsonb)='object'),
    CHECK(snapshot::jsonb->>'goal_id'=goal_id::text),
    CHECK(snapshot::jsonb->>'goal_version'=goal_version::text),
    CHECK(snapshot::jsonb->>'selection_id'=selection_id::text),
    CHECK(snapshot::jsonb->>'strategy_id'=strategy_id::text),
    CHECK(snapshot::jsonb->>'recommendation'=recommendation),
    CHECK(snapshot::jsonb->>'reviewable'='true'),
    FOREIGN KEY(goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(selection_id,strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_strategy_selections(selection_id,strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(previous_learning_id,goal_id,user_id,instance_id)
        REFERENCES goal_learning_reviews(learning_id,goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_goal_learning_reviews BEFORE UPDATE OR DELETE ON goal_learning_reviews
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();
-- Exact selected-strategy/run lookup is bounded by the owner at read time.
CREATE INDEX goal_learning_variant_scope_idx ON personalized_procedures(user_id,instance_id,goal_id,strategy_id);
CREATE INDEX goal_learning_run_variant_idx ON procedure_runs(variant_id,created_at DESC,run_id);
