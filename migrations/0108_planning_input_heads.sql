-- F11.2: planning input facts are retained in the existing immutable
-- Goal journal, not duplicated in a mutable capacity ledger. Exact scoped
-- latest-head reads use a narrow index; no unbounded history retrieval.
CREATE INDEX goal_planning_input_head_idx
    ON events (user_id, instance_id, (payload->>'kind'),
               (payload->>'subject_id'), stream_sequence DESC)
    WHERE event_type='goal.planning.input.recorded.v1';
