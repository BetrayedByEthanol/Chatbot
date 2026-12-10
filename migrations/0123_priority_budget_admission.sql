-- F4c: retain historical priorities as unknown; never backfill invented values.
ALTER TABLE model_dispatches
    ADD COLUMN priority_class text CHECK (priority_class IN ('P0','P1','P2')),
    ADD COLUMN budget_policy_revision bigint,
    ADD COLUMN budget_findings jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(budget_findings)='array' AND jsonb_array_length(budget_findings)<=128),
    ADD COLUMN input_bound_kind text CHECK (input_bound_kind IN ('CONFIGURED','ESTIMATED')),
    ADD FOREIGN KEY (user_id,budget_policy_revision)
        REFERENCES execution_budget_revisions(user_id,revision);
ALTER TABLE model_dispatches DROP CONSTRAINT model_dispatches_reason_check;
ALTER TABLE model_dispatches ADD CONSTRAINT model_dispatches_reason_check CHECK (reason IN (
    'ADMITTED','COMPLETED','MODEL_UNAVAILABLE','INTERNAL_ERROR','NO_POLICY','DISABLED',
    'PROVIDER_DISABLED','PROFILE_DISABLED','WORKLOAD_DENIED','CAPABILITY_MISSING','DATA_DENIED',
    'PERSONA_RESTRICTED','CONTEXT_LIMIT','OUTPUT_LIMIT','UNSUPPORTED','CAPACITY','SOURCE_BUSY',
    'STALE_REGISTRY','CONFIRMED_STOPPED','BUDGET'));
