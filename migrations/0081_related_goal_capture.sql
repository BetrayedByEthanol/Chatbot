-- P3-F2.2a: immutable co-requested draft groups, one pending challenge
-- at a time. A group is NOT a goal, dependency, execution grant or parent.
CREATE TABLE goal_conversation_groups (
    group_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    source_turn_id uuid NOT NULL,
    drafts jsonb NOT NULL CHECK(jsonb_typeof(drafts)='array'
        AND jsonb_array_length(drafts) BETWEEN 2 AND 4),
    created_event_id uuid NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(group_id,user_id,instance_id,conversation_id,selection_generation),
    UNIQUE(user_id,instance_id,conversation_id,source_turn_id),
    FOREIGN KEY(conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(created_event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_goal_conversation_group
    BEFORE UPDATE OR DELETE ON goal_conversation_groups
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();

ALTER TABLE goal_conversation_candidates
    ADD COLUMN related_group_id uuid,
    ADD COLUMN related_position integer,
    ADD COLUMN previous_group_decision text;
ALTER TABLE goal_conversation_candidates
    ADD CONSTRAINT related_goal_candidate_scope_fk
        FOREIGN KEY(related_group_id,user_id,instance_id,conversation_id,selection_generation)
        REFERENCES goal_conversation_groups(group_id,user_id,instance_id,conversation_id,selection_generation),
    ADD CONSTRAINT related_goal_candidate_position_check CHECK(
        (related_group_id IS NULL AND related_position IS NULL AND previous_group_decision IS NULL)
        OR (related_group_id IS NOT NULL AND related_position IS NOT NULL
            AND related_position BETWEEN 1 AND 4
            AND ((previous_group_decision IS NULL AND (related_position=1 OR version>1))
                 OR (previous_group_decision IN ('APPROVED','REJECTED')
                     AND related_position>1 AND version=1
                     AND previous_group_decision IS NOT NULL)))
    ),
    ADD CONSTRAINT related_goal_candidate_revision_uq UNIQUE(related_group_id,related_position,version);
-- No change to one-pending partial unique index or response/turn uniqueness.
CREATE INDEX goal_conversation_groups_scope_idx
    ON goal_conversation_groups(user_id,instance_id,created_at DESC);
