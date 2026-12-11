-- Exact local operator reconciliation evidence, no application authority.
CREATE TABLE operator_reconciliation_receipts (
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    principal_id uuid NOT NULL,
    request_id uuid NOT NULL,
    operation_id uuid NOT NULL,
    expected_version bigint NOT NULL CHECK(expected_version BETWEEN 0 AND 9223372036854775806),
    result_version bigint NOT NULL CHECK(result_version=expected_version+1),
    result_status text NOT NULL CHECK(result_status IN ('COMPLETED','FAILED')),
    outcome text NOT NULL CHECK(outcome IN ('CONFIRMED','FAILED')),
    evidence_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    approval_sha256 text NOT NULL CHECK(approval_sha256 ~ '^[0-9a-f]{64}$'),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,instance_id,request_id),
    UNIQUE(operation_id),
    CHECK((outcome='CONFIRMED' AND result_status='COMPLETED') OR
          (outcome='FAILED' AND result_status='FAILED')),
    FOREIGN KEY(operation_id,user_id,instance_id) REFERENCES operations(operation_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_operator_reconciliation_receipts BEFORE UPDATE OR DELETE
    ON operator_reconciliation_receipts FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();
