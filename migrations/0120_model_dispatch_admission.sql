-- F3b: durable per-user/profile local request admission and attribution.
-- This is not a second scheduler or token/cost ledger. ACTIVE means a local
-- request was admitted, not proof of provider receipt. An interrupted host
-- leaves a conservative reservation until explicitly reconciled.
CREATE TABLE model_dispatches (
    dispatch_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    registry_revision bigint,
    profile_id uuid,
    provider_id uuid,
    workload text CHECK (workload IN (
      'CONVERSATION','SHORT_SUMMARY','LONG_SUMMARY','COGNITIVE_REFLECTION',
      'MEMORY_EXTRACTION','INTENT_ANALYSIS','EMOTION_ANALYSIS','GOAL_EVALUATION',
      'STRATEGY_REVIEW','PROCEDURE_ADVICE','RESEARCH','TOOL_SELECTION',
      'TOOL_DEVELOPMENT','CODE_REVIEW','EMBEDDINGS','SEMANTIC_REVIEW')),
    capability text NOT NULL CHECK (capability IN ('TEXT','STRUCTURED')),
    data_class text NOT NULL CHECK (data_class IN ('PRIVATE','SYNTHETIC')),
    source_kind text NOT NULL CHECK (source_kind IN ('TURN','OPERATION','DELIVERY','REVIEW','PROBE')),
    source_id uuid NOT NULL,
    claim_generation bigint CHECK (claim_generation>0),
    context_chars integer NOT NULL CHECK (context_chars BETWEEN 1 AND 1000000),
    output_tokens integer CHECK (output_tokens BETWEEN 1 AND 8192),
    routing_mode text CHECK (routing_mode IN ('FIXED','FALLBACK','ADAPTIVE','DISABLED')),
    decisions jsonb NOT NULL CHECK (jsonb_typeof(decisions)='array'
        AND jsonb_array_length(decisions)<=32 AND octet_length(decisions::text)<=16384),
    status text NOT NULL CHECK (status IN ('ACTIVE','SUCCEEDED','FAILED','REJECTED','STOPPED')),
    reason text NOT NULL CHECK (reason IN ('ADMITTED','COMPLETED','MODEL_UNAVAILABLE','INTERNAL_ERROR',
        'NO_POLICY','DISABLED','PROVIDER_DISABLED','PROFILE_DISABLED','WORKLOAD_DENIED',
        'CAPABILITY_MISSING','DATA_DENIED','PERSONA_RESTRICTED','CONTEXT_LIMIT','OUTPUT_LIMIT',
        'UNSUPPORTED','CAPACITY','SOURCE_BUSY','STALE_REGISTRY','CONFIRMED_STOPPED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    owner_committed_at timestamptz,
    owner_result_id uuid,
    UNIQUE (user_id,instance_id,dispatch_id),
    FOREIGN KEY (user_id,instance_id) REFERENCES persona_instances(user_id,id),
    FOREIGN KEY (user_id,registry_revision) REFERENCES model_registry_revisions(user_id,revision),
    CHECK ((status='ACTIVE')=(finished_at IS NULL)),
    CHECK ((profile_id IS NULL)=(provider_id IS NULL)),
    CHECK (status='REJECTED' OR (profile_id IS NOT NULL AND registry_revision IS NOT NULL)),
    CHECK ((source_kind='PROBE')=(data_class='SYNTHETIC')),
    CHECK (source_kind='PROBE' OR workload IS NOT NULL),
    CHECK ((source_kind IN ('OPERATION','DELIVERY'))=(claim_generation IS NOT NULL)),
    CHECK ((owner_result_id IS NULL)=(owner_committed_at IS NULL)),
    CHECK (owner_committed_at IS NULL OR status='SUCCEEDED')
);
CREATE INDEX model_dispatch_active_profile_idx
    ON model_dispatches(user_id,profile_id) WHERE status='ACTIVE';
CREATE UNIQUE INDEX model_dispatch_active_source_idx
    ON model_dispatches(user_id,instance_id,source_kind,source_id) WHERE status='ACTIVE';
CREATE INDEX model_dispatch_source_idx
    ON model_dispatches(user_id,instance_id,source_kind,source_id,created_at DESC,dispatch_id DESC);
CREATE INDEX model_dispatch_scope_idx
    ON model_dispatches(user_id,instance_id,created_at DESC,dispatch_id DESC);
