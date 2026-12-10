-- F4a: one accounting record per existing dispatch. NULL means unknown.
-- No historical backfill, token estimates, prices, or budget authority.
ALTER TABLE model_dispatches
    ADD COLUMN usage_version smallint CHECK (usage_version = 1),
    ADD COLUMN input_tokens_reported integer CHECK (input_tokens_reported >= 0),
    ADD COLUMN output_tokens_reported integer CHECK (output_tokens_reported >= 0),
    ADD COLUMN cached_input_tokens_reported integer CHECK (cached_input_tokens_reported >= 0),
    ADD COLUMN reasoning_output_tokens_reported integer CHECK (reasoning_output_tokens_reported >= 0),
    ADD COLUMN invocation_duration_ms bigint CHECK (invocation_duration_ms >= 0),
    ADD CONSTRAINT model_usage_finalized CHECK (
        (usage_version IS NULL AND input_tokens_reported IS NULL
            AND output_tokens_reported IS NULL AND cached_input_tokens_reported IS NULL
            AND reasoning_output_tokens_reported IS NULL AND invocation_duration_ms IS NULL)
        OR (usage_version IS NOT NULL AND status IN ('SUCCEEDED','FAILED')
            AND invocation_duration_ms IS NOT NULL)
    ),
    ADD CONSTRAINT model_usage_cached_subset CHECK (
        cached_input_tokens_reported IS NULL OR
        (input_tokens_reported IS NOT NULL AND cached_input_tokens_reported <= input_tokens_reported)
    ),
    ADD CONSTRAINT model_usage_reasoning_subset CHECK (
        reasoning_output_tokens_reported IS NULL OR
        (output_tokens_reported IS NOT NULL AND reasoning_output_tokens_reported <= output_tokens_reported)
    );
