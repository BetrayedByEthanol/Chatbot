-- F12.3: optional exact obstacle-context pin on existing immutable method review.
-- Scoped user reports use the existing Goal evidence event; no mutable scope ledger.
ALTER TABLE procedure_contribution_reviews
    ADD COLUMN obstacle_context_sha256 text
        CHECK (obstacle_context_sha256 ~ '^[0-9a-f]{64}$');

CREATE INDEX goal_method_obstacle_inventory_idx
    ON goal_evidence (user_id,instance_id,goal_id,goal_version,evidence_id)
    WHERE evidence_kind='OBSTACLE';
