-- P3-F5: approved bibliographic research, exact attempts and candidate pins.
-- Staging is intentionally independent of P0 enqueue, as for other producers.
CREATE TABLE external_strategy_research (
    research_id uuid PRIMARY KEY,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=1),
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    provider text NOT NULL CHECK(provider='CROSSREF'),
    query text NOT NULL CHECK(char_length(query) BETWEEN 2 AND 100),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(research_id,user_id,instance_id),
    UNIQUE(research_id,goal_id,user_id,instance_id),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(goal_id,user_id,instance_id) REFERENCES goal_records(goal_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX external_research_scope_idx ON external_strategy_research(user_id,instance_id,created_at);
CREATE TRIGGER immutable_external_research BEFORE UPDATE OR DELETE ON external_strategy_research
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

CREATE TABLE external_strategy_research_results (
    research_id uuid NOT NULL,
    claim_generation bigint NOT NULL CHECK(claim_generation>=1),
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    payload text NOT NULL CHECK(char_length(payload) BETWEEN 2 AND 5000),
    content_sha256 text NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    retrieved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY(research_id,claim_generation),
    UNIQUE(research_id,claim_generation,user_id,instance_id),
    CHECK(expires_at>retrieved_at AND expires_at<=retrieved_at+interval '7 days'),
    CHECK(jsonb_typeof(payload::jsonb)='array' AND jsonb_array_length(payload::jsonb)<=4),
    CHECK(content_sha256=encode(sha256(convert_to(payload,'UTF8')),'hex')),
    FOREIGN KEY(research_id,user_id,instance_id)
        REFERENCES external_strategy_research(research_id,user_id,instance_id),
    FOREIGN KEY(research_id) REFERENCES operations(operation_id)
);
CREATE TRIGGER immutable_external_research_results BEFORE UPDATE OR DELETE ON external_strategy_research_results
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

CREATE TABLE goal_strategy_external_sources (
    strategy_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    research_id uuid NOT NULL,
    claim_generation bigint NOT NULL,
    ordinal integer NOT NULL CHECK(ordinal BETWEEN 1 AND 4),
    content_sha256 text NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY(strategy_id,ordinal),
    FOREIGN KEY(strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_strategy_research(strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(research_id,goal_id,user_id,instance_id)
        REFERENCES external_strategy_research(research_id,goal_id,user_id,instance_id),
    FOREIGN KEY(research_id,claim_generation,user_id,instance_id)
        REFERENCES external_strategy_research_results(research_id,claim_generation,user_id,instance_id)
);
CREATE TRIGGER immutable_external_strategy_sources BEFORE UPDATE OR DELETE ON goal_strategy_external_sources
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

-- Currentness of a completed retrieval does not depend on later goal
-- version increments or persona reselection: historical result provenance
-- remains usable until source withdrawal, expiry or integrity failure.
CREATE FUNCTION external_research_result_current(uid uuid,iid uuid,rid uuid,gen bigint)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM external_strategy_research j
        JOIN external_strategy_research_results r ON r.research_id=j.research_id
            AND r.user_id=j.user_id AND r.instance_id=j.instance_id
        JOIN operations o ON o.operation_id=j.research_id AND o.user_id=j.user_id
            AND o.instance_id=j.instance_id
        JOIN events e ON e.event_id=j.event_id AND e.user_id=j.user_id AND e.instance_id=j.instance_id
        WHERE j.user_id=uid AND j.instance_id=iid AND j.research_id=rid
          AND r.claim_generation=gen AND r.expires_at>clock_timestamp()
          AND r.content_sha256=encode(sha256(convert_to(r.payload,'UTF8')),'hex')
          AND o.status='COMPLETED' AND o.operation_type='research.crossref.v1'
          AND o.claim_generation=gen AND o.selection_generation=j.selection_generation
          AND o.result_ref='external-research:'||rid::text||':'||gen::text
          AND e.event_type='goal.external_research.staged.v1'
          AND e.trust_level='AUTHENTICATED_USER'
          AND e.payload->>'research_id'=rid::text AND e.payload->>'goal_id'=j.goal_id::text
          AND e.payload->>'goal_version'=j.goal_version::text AND e.payload->>'provider'=j.provider
          AND e.payload->>'query_sha256'=encode(sha256(convert_to(j.query,'UTF8')),'hex')
          AND e.payload->>'source_turn_id'=j.source_turn_id::text
          AND e.payload->>'approval_turn_id'=j.approval_turn_id::text
          AND workflow_source_current(uid,iid,j.source_conversation_id,j.source_turn_id,j.approval_turn_id)
    )
$$;

CREATE FUNCTION external_strategy_references_current(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (SELECT 1 FROM goal_strategy_external_sources x
                    WHERE x.user_id=uid AND x.instance_id=iid AND x.strategy_id=sid)
       AND NOT EXISTS (
          SELECT 1 FROM goal_strategy_external_sources x
          JOIN external_strategy_research_results r ON r.research_id=x.research_id
             AND r.claim_generation=x.claim_generation AND r.user_id=x.user_id
             AND r.instance_id=x.instance_id
          JOIN external_strategy_research j ON j.research_id=x.research_id
          JOIN goal_strategy_research g ON g.strategy_id=x.strategy_id
          WHERE x.user_id=uid AND x.instance_id=iid AND x.strategy_id=sid
            AND (NOT external_research_result_current(uid,iid,x.research_id,x.claim_generation)
                 OR x.content_sha256<>r.content_sha256
                 OR x.ordinal>jsonb_array_length(r.payload::jsonb)
                 OR g.goal_version<>j.goal_version
                 OR g.research_conversation_id<>j.source_conversation_id
                 OR g.research_turn_id<>j.source_turn_id
                 OR g.research_approval_turn_id<>j.approval_turn_id))
$$;

-- Existing local source eligibility is unchanged; external candidates use
-- the same downstream strategy/variant/Operation evidence fence.
CREATE OR REPLACE FUNCTION strategy_research_usable(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (SELECT 1 FROM goal_strategies s
        WHERE s.user_id=uid AND s.instance_id=iid AND s.strategy_id=sid)
    AND (NOT EXISTS (SELECT 1 FROM goal_strategy_research r
        WHERE r.user_id=uid AND r.instance_id=iid AND r.strategy_id=sid)
    OR (
        strategy_research_sources_current(uid,iid,sid)
        AND (external_strategy_references_current(uid,iid,sid)
          OR (NOT EXISTS (SELECT 1 FROM goal_strategy_external_sources x
              WHERE x.strategy_id=sid AND x.user_id=uid AND x.instance_id=iid)
        AND EXISTS (SELECT 1 FROM goal_strategy_research_sources p
            WHERE p.user_id=uid AND p.instance_id=iid AND p.strategy_id=sid)
        AND NOT EXISTS (
            SELECT 1 FROM goal_strategy_research_sources p
            LEFT JOIN memory_knowledge_documents d ON d.document_id=p.document_id
              AND d.user_id=p.user_id AND d.instance_id=p.instance_id
            LEFT JOIN memory_knowledge_versions v ON v.document_id=p.document_id
              AND v.version=p.version AND v.user_id=p.user_id AND v.instance_id=p.instance_id
            LEFT JOIN memory_knowledge_passages passage ON passage.document_id=p.document_id
              AND passage.version=p.version AND passage.position=p.position
              AND passage.user_id=p.user_id AND passage.instance_id=p.instance_id
            WHERE p.user_id=uid AND p.instance_id=iid AND p.strategy_id=sid
              AND (
                d.document_id IS NULL OR d.current_version<>p.version
                OR d.record_status<>'ACTIVE' OR d.privacy_class<>'NORMAL'
                OR (d.expires_at IS NOT NULL AND d.expires_at<=clock_timestamp())
                OR v.document_id IS NULL OR v.privacy_class<>'NORMAL'
                OR (v.expires_at IS NOT NULL AND v.expires_at<=clock_timestamp())
                OR NOT workflow_source_current(v.user_id,v.instance_id,
                       v.source_conversation_id,v.evidence_turn_id,v.approval_turn_id)
                OR v.content_sha256 IS DISTINCT FROM p.content_sha256
                OR v.content_sha256 IS DISTINCT FROM encode(sha256(convert_to(v.content,'UTF8')),'hex')
                OR passage.document_id IS NULL
                OR passage.passage_text IS DISTINCT FROM substring(
                       v.content FROM passage.start_offset+1 FOR passage.end_offset-passage.start_offset)
              )
        )
    ))))
$$;
