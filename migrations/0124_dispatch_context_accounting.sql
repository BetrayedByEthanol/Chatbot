-- F4d: immutable, text-free context allocation at admission. Historical rows
-- remain NULL; do not reconstruct prompts or infer category token counts.
ALTER TABLE model_dispatches ADD COLUMN context_allocation jsonb
    CHECK (context_allocation IS NULL OR (
        jsonb_typeof(context_allocation)='object'
        AND octet_length(context_allocation::text)<=16384
        AND context_allocation->>'version'='1'
        AND context_allocation->>'unit'='characters'
        AND (context_allocation->>'message_chars')::integer=context_chars
    ));
