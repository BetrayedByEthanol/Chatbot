-- F8.3: append-only, exact material Procedure revision contribution review.
-- A review supplies no Task, operation or execution grant.
CREATE TABLE procedure_contribution_reviews (
    review_id uuid PRIMARY KEY,
    variant_id uuid NOT NULL,
    variant_revision integer NOT NULL CHECK(variant_revision>=2),
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    selection_id uuid NOT NULL REFERENCES goal_strategy_selections(selection_id),
    reviewed_goal_version bigint NOT NULL CHECK(reviewed_goal_version>=1),
    goal_signature text NOT NULL CHECK(goal_signature ~ '^[0-9a-f]{64}$'),
    review_revision bigint NOT NULL CHECK(review_revision>=1),
    previous_review_id uuid UNIQUE,
    goal_quote text NOT NULL CHECK(char_length(goal_quote) BETWEEN 1 AND 600),
    method_quote text NOT NULL CHECK(char_length(method_quote) BETWEEN 1 AND 800),
    reason text NOT NULL CHECK(char_length(reason) BETWEEN 10 AND 800),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(variant_id,variant_revision,review_revision),
    UNIQUE(review_id,variant_id,variant_revision,user_id,instance_id),
    CHECK((review_revision=1)=(previous_review_id IS NULL)),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(variant_id,user_id,instance_id)
        REFERENCES personalized_procedures(variant_id,user_id,instance_id),
    FOREIGN KEY(variant_id,variant_revision,user_id,instance_id)
        REFERENCES personalized_procedure_revisions(variant_id,revision,user_id,instance_id),
    FOREIGN KEY(goal_id,user_id,instance_id)
        REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(previous_review_id,variant_id,variant_revision,user_id,instance_id)
        REFERENCES procedure_contribution_reviews(review_id,variant_id,variant_revision,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_procedure_contribution_reviews
    BEFORE UPDATE OR DELETE ON procedure_contribution_reviews
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

ALTER TABLE background_alignment_task_checks
  DROP CONSTRAINT background_alignment_task_checks_reason_check,
  ADD CONSTRAINT background_alignment_task_checks_reason_check CHECK (reason IN (
    'VALIDATED','NOT_AGENT_WORK','TASK_INACTIVE','GOAL_INACTIVE',
    'GOAL_LINEAGE_UNVERIFIED','GOAL_LINEAGE_INVALID',
    'PREREQUISITE_UNMET','PRIORITY_SUSPENDED','EXCLUSIVE_OTHER',
    'DEADLINE_EXPIRED','MISSING_APPROVED_RUN','RUN_INACTIVE',
    'PROCEDURE_SCOPE_INVALID','PROCEDURE_REVISION_CHANGED','PROCEDURE_CONTRIBUTION_REVIEW',
    'STRATEGY_CHANGED','STEP_CAPABILITY_MISMATCH','SOURCE_UNVERIFIED',
    'GOAL_PREREQUISITE_UNFINISHED','GOAL_DEPENDENCY_REASSESSMENT'
  ));
