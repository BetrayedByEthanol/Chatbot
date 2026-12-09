-- P3.5-F2a: per-scope collection order for resumable bounded tail reads.
-- No global sequence is exposed. Historical metadata is assigned an initial
-- order by recorded time; all new collection order follows the scope lock.
ALTER TABLE diagnostic_collection_scopes
    ADD COLUMN last_sequence bigint NOT NULL DEFAULT 0 CHECK(last_sequence>=0);
ALTER TABLE collected_diagnostics ADD COLUMN collection_sequence bigint;
WITH ranked AS (
    SELECT record_id,row_number() OVER (
        PARTITION BY user_id,instance_id ORDER BY recorded_at,record_id
    ) AS seq FROM collected_diagnostics
)
UPDATE collected_diagnostics d SET collection_sequence=r.seq
    FROM ranked r WHERE d.record_id=r.record_id;
UPDATE diagnostic_collection_scopes s SET last_sequence=(
    SELECT coalesce(max(d.collection_sequence),0) FROM collected_diagnostics d
    WHERE d.user_id=s.user_id AND d.instance_id=s.instance_id
);
ALTER TABLE collected_diagnostics ALTER COLUMN collection_sequence SET NOT NULL,
    ADD CONSTRAINT diagnostic_collection_sequence_positive CHECK(collection_sequence>=1),
    ADD CONSTRAINT diagnostic_collection_sequence_unique UNIQUE(user_id,instance_id,collection_sequence);
