-- Review is not physical deletion, consent, or an executable retention schedule.
-- Keep the original user request immutable and add exact, append-only reviews.
ALTER TABLE memory_erasure_requests ADD UNIQUE(user_id,instance_id,memory_id,request_id,requested_version);
CREATE TABLE memory_retention_reviews (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    memory_id uuid NOT NULL,
    erasure_request_id uuid NOT NULL,
    requested_version bigint NOT NULL CHECK(requested_version>=1),
    review_revision bigint NOT NULL CHECK(review_revision>=1),
    request_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    blocker text NOT NULL CHECK(blocker IN ('POLICY_UNAPPROVED','COPY_INVENTORY_INCOMPLETE','OWNER_ERASURE_CONTRACT_MISSING')),
    policy_ref uuid,
    inventory_ref uuid,
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,memory_id,review_revision),
    UNIQUE(user_id,instance_id,request_id),
    CHECK((blocker='POLICY_UNAPPROVED')=(policy_ref IS NULL)),
    CHECK(blocker<>'OWNER_ERASURE_CONTRACT_MISSING' OR inventory_ref IS NOT NULL),
    FOREIGN KEY(user_id,instance_id,memory_id,erasure_request_id,requested_version)
        REFERENCES memory_erasure_requests(user_id,instance_id,memory_id,request_id,requested_version),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_memory_retention_reviews BEFORE UPDATE OR DELETE
    ON memory_retention_reviews FOR EACH ROW EXECUTE FUNCTION protect_private_admin_evidence();
