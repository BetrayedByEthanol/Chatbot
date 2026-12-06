-- P3-F7.3a: immutable direct contribution and bounded planning reviews.
-- Neither review changes the approved objective or authorizes execution.
CREATE TABLE goal_contribution_reviews (
    review_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    parent_goal_id uuid NOT NULL,
    child_goal_id uuid NOT NULL,
    reviewed_parent_version bigint NOT NULL CHECK(reviewed_parent_version>=1),
    reviewed_child_version bigint NOT NULL CHECK(reviewed_child_version>=1),
    review_revision bigint NOT NULL CHECK(review_revision>=1),
    previous_review_id uuid UNIQUE,
    decision text NOT NULL CHECK(decision IN ('ACCEPT','RETIRE')),
    parent_signature text NOT NULL CHECK(parent_signature ~ '^[0-9a-f]{64}$'),
    child_signature text NOT NULL CHECK(child_signature ~ '^[0-9a-f]{64}$'),
    parent_quote text CHECK(char_length(parent_quote) BETWEEN 1 AND 600),
    child_quote text CHECK(char_length(child_quote) BETWEEN 1 AND 600),
    reason text NOT NULL CHECK(char_length(reason) BETWEEN 1 AND 400),
    parent_evidence_ids uuid[] NOT NULL CHECK(cardinality(parent_evidence_ids)<=3),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(child_goal_id,review_revision),
    UNIQUE(review_id,child_goal_id,parent_goal_id,user_id,instance_id),
    CHECK(parent_goal_id<>child_goal_id),
    CHECK(source_turn_id<>approval_turn_id),
    CHECK((review_revision=1)=(previous_review_id IS NULL)),
    CHECK((decision='ACCEPT' AND parent_quote IS NOT NULL AND child_quote IS NOT NULL)
       OR (decision='RETIRE' AND previous_review_id IS NOT NULL
           AND parent_quote IS NULL AND child_quote IS NULL AND cardinality(parent_evidence_ids)=0)),
    FOREIGN KEY(parent_goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(child_goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(previous_review_id,child_goal_id,parent_goal_id,user_id,instance_id)
        REFERENCES goal_contribution_reviews(review_id,child_goal_id,parent_goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_goal_contribution_review BEFORE UPDATE OR DELETE ON goal_contribution_reviews
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();
CREATE INDEX goal_evidence_version_idx ON goal_evidence(goal_id,goal_version DESC);

CREATE TABLE goal_plan_reviews (
    review_id uuid PRIMARY KEY,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=1),
    review_revision bigint NOT NULL CHECK(review_revision>=1),
    previous_review_id uuid UNIQUE,
    decision text NOT NULL CHECK(decision IN ('SUFFICIENT_FOR_NOW','ADDITIONAL_BRANCH_NEEDED')),
    reason text NOT NULL CHECK(char_length(reason) BETWEEN 1 AND 400),
    snapshot text NOT NULL CHECK(char_length(snapshot) BETWEEN 2 AND 48000),
    snapshot_sha256 text NOT NULL CHECK(snapshot_sha256=encode(sha256(convert_to(snapshot,'UTF8')),'hex')),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(goal_id,review_revision),
    UNIQUE(review_id,goal_id,user_id,instance_id),
    CHECK((review_revision=1)=(previous_review_id IS NULL)),
    CHECK(source_turn_id<>approval_turn_id),
    CHECK(snapshot::jsonb->>'goal_id'=goal_id::text),
    CHECK(snapshot::jsonb->>'goal_version'=goal_version::text),
    CHECK(snapshot::jsonb->>'reviewable'='true'),
    FOREIGN KEY(goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(previous_review_id,goal_id,user_id,instance_id)
        REFERENCES goal_plan_reviews(review_id,goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_goal_plan_review BEFORE UPDATE OR DELETE ON goal_plan_reviews
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();
