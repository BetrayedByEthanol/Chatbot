-- F10.3: extend the existing immutable same-window assessment stream.
-- Preserve old rows, approval hashes, and independent-result semantics.
ALTER TABLE goal_outcome_assessments
    ADD COLUMN recurring_metric jsonb,
    ADD COLUMN recurring_metric_sha256 text;

-- 0079 used unnamed CHECKs. Locate precisely its two basis constraints
-- by their expression, rather than relying on generated constraint names.
DO $$
DECLARE
    item record;
    n integer := 0;
BEGIN
    FOR item IN SELECT conname FROM pg_constraint
        WHERE conrelid='goal_outcome_assessments'::regclass AND contype='c'
          AND pg_get_constraintdef(oid) LIKE '%VERIFIED_AGENT_TASK%'
          AND pg_get_constraintdef(oid) LIKE '%basis%'
    LOOP
        EXECUTE format('ALTER TABLE goal_outcome_assessments DROP CONSTRAINT %I',item.conname);
        n := n+1;
    END LOOP;
    IF n<>2 THEN RAISE EXCEPTION 'unexpected Goal assessment basis constraints: %',n; END IF;
END $$;

ALTER TABLE goal_outcome_assessments
    ADD CONSTRAINT goal_outcome_basis_v2_check CHECK(basis IN
        ('USER_REPORTS','VERIFIED_AGENT_TASK','INSUFFICIENT_EVIDENCE','RECURRING_USER_COUNT')),
    ADD CONSTRAINT goal_outcome_evidence_v2_check CHECK(
          (basis='VERIFIED_AGENT_TASK' AND disposition='MET'
               AND task_id IS NOT NULL AND completion_id IS NOT NULL)
       OR (basis='USER_REPORTS' AND disposition IN ('MET','NOT_MET')
               AND task_id IS NULL AND completion_id IS NULL)
       OR (basis='INSUFFICIENT_EVIDENCE' AND disposition='UNKNOWN'
               AND task_id IS NULL AND completion_id IS NULL)
       OR (basis='RECURRING_USER_COUNT' AND disposition IN ('MET','UNKNOWN')
               AND task_id IS NULL AND completion_id IS NULL)),
    ADD CONSTRAINT goal_outcome_recurring_snapshot_check CHECK(
        (basis='RECURRING_USER_COUNT' AND recurring_metric IS NOT NULL
            AND jsonb_typeof(recurring_metric)='object'
            AND recurring_metric_sha256 IS NOT NULL
            AND recurring_metric_sha256 ~ '^[0-9a-f]{64}$'
            AND octet_length(recurring_metric::text)<=24000)
        OR (basis<>'RECURRING_USER_COUNT' AND recurring_metric IS NULL AND recurring_metric_sha256 IS NULL));
