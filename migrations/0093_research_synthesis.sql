-- P3-F5b: separately approved licensed source retrieval + structured synthesis.
CREATE TABLE research_synthesis_jobs (
    synthesis_id uuid PRIMARY KEY,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    goal_version bigint NOT NULL CHECK(goal_version>=1),
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    research_id uuid NOT NULL,
    reference_generation bigint NOT NULL CHECK(reference_generation>=1),
    reference_ordinal integer NOT NULL CHECK(reference_ordinal BETWEEN 1 AND 4),
    reference_sha256 text NOT NULL CHECK(reference_sha256 ~ '^[0-9a-f]{64}$'),
    doi text NOT NULL CHECK(char_length(doi) BETWEEN 8 AND 210),
    input_payload text NOT NULL CHECK(char_length(input_payload) BETWEEN 2 AND 4000),
    input_sha256 text NOT NULL CHECK(input_sha256=encode(sha256(convert_to(input_payload,'UTF8')),'hex')),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(synthesis_id,user_id,instance_id),
    UNIQUE(synthesis_id,goal_id,user_id,instance_id),
    CHECK(source_turn_id<>approval_turn_id),
    FOREIGN KEY(research_id,goal_id,user_id,instance_id)
        REFERENCES external_strategy_research(research_id,goal_id,user_id,instance_id),
    FOREIGN KEY(research_id,reference_generation,user_id,instance_id)
        REFERENCES external_strategy_research_results(research_id,claim_generation,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE INDEX research_synthesis_scope_idx ON research_synthesis_jobs(user_id,instance_id,created_at);
CREATE TRIGGER immutable_research_synthesis_jobs BEFORE UPDATE OR DELETE ON research_synthesis_jobs
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

CREATE TABLE research_synthesis_results (
    synthesis_id uuid NOT NULL,
    claim_generation bigint NOT NULL CHECK(claim_generation>=1),
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    payload text NOT NULL CHECK(char_length(payload) BETWEEN 2 AND 16000),
    content_sha256 text NOT NULL CHECK(content_sha256=encode(sha256(convert_to(payload,'UTF8')),'hex')),
    retrieved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY(synthesis_id,claim_generation),
    UNIQUE(synthesis_id,claim_generation,user_id,instance_id),
    CHECK(expires_at>retrieved_at AND expires_at<=retrieved_at+interval '7 days'),
    CHECK(jsonb_typeof(payload::jsonb)='object'),
    FOREIGN KEY(synthesis_id,user_id,instance_id)
        REFERENCES research_synthesis_jobs(synthesis_id,user_id,instance_id),
    FOREIGN KEY(synthesis_id) REFERENCES operations(operation_id)
);
CREATE TRIGGER immutable_research_synthesis_results BEFORE UPDATE OR DELETE ON research_synthesis_results
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

CREATE TABLE goal_strategy_synthesis_links (
    strategy_id uuid PRIMARY KEY,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    synthesis_id uuid NOT NULL,
    claim_generation bigint NOT NULL CHECK(claim_generation>=1),
    content_sha256 text NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    review_note text NOT NULL CHECK(char_length(review_note) BETWEEN 10 AND 400),
    FOREIGN KEY(strategy_id,goal_id,user_id,instance_id)
        REFERENCES goal_strategy_research(strategy_id,goal_id,user_id,instance_id),
    FOREIGN KEY(synthesis_id,goal_id,user_id,instance_id)
        REFERENCES research_synthesis_jobs(synthesis_id,goal_id,user_id,instance_id),
    FOREIGN KEY(synthesis_id,claim_generation,user_id,instance_id)
        REFERENCES research_synthesis_results(synthesis_id,claim_generation,user_id,instance_id)
);
CREATE TRIGGER immutable_goal_strategy_synthesis_links BEFORE UPDATE OR DELETE ON goal_strategy_synthesis_links
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

-- Authoritative source and approval evidence; no current Goal version
-- requirement for already completed snapshots.
CREATE FUNCTION research_synthesis_input_current(uid uuid,iid uuid,sid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM research_synthesis_jobs j
        JOIN external_strategy_research_results r ON r.research_id=j.research_id
            AND r.claim_generation=j.reference_generation AND r.user_id=j.user_id
            AND r.instance_id=j.instance_id
        JOIN external_strategy_research parent ON parent.research_id=j.research_id
            AND parent.user_id=j.user_id AND parent.instance_id=j.instance_id
        JOIN events e ON e.event_id=j.event_id AND e.user_id=j.user_id AND e.instance_id=j.instance_id
        WHERE j.user_id=uid AND j.instance_id=iid AND j.synthesis_id=sid
          AND j.goal_version=parent.goal_version
          AND j.input_sha256=encode(sha256(convert_to(j.input_payload,'UTF8')),'hex')
          AND j.reference_sha256=r.content_sha256
          AND (r.payload::jsonb->(j.reference_ordinal-1)->>'doi')=j.doi
          AND external_research_result_current(uid,iid,j.research_id,j.reference_generation)
          AND e.event_type='goal.research_synthesis.staged.v1'
          AND e.trust_level='AUTHENTICATED_USER'
          AND e.payload->>'synthesis_id'=sid::text AND e.payload->>'goal_id'=j.goal_id::text
          AND e.payload->>'goal_version'=j.goal_version::text
          AND e.payload->>'input_sha256'=j.input_sha256
          AND e.payload->>'doi'=j.doi
          AND e.payload->'reference'->>'research_id'=j.research_id::text
          AND e.payload->'reference'->>'claim_generation'=j.reference_generation::text
          AND e.payload->'reference'->>'ordinal'=j.reference_ordinal::text
          AND e.payload->'reference'->>'content_sha256'=j.reference_sha256
          AND e.payload->>'source_turn_id'=j.source_turn_id::text
          AND e.payload->>'approval_turn_id'=j.approval_turn_id::text
          AND workflow_source_current(uid,iid,j.source_conversation_id,j.source_turn_id,j.approval_turn_id)
    )
$$;

CREATE FUNCTION research_synthesis_result_current(uid uuid,iid uuid,sid uuid,gen bigint)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM research_synthesis_jobs j
        JOIN research_synthesis_results r ON r.synthesis_id=j.synthesis_id
            AND r.user_id=j.user_id AND r.instance_id=j.instance_id
        JOIN operations o ON o.operation_id=j.synthesis_id AND o.user_id=j.user_id
            AND o.instance_id=j.instance_id
        WHERE j.user_id=uid AND j.instance_id=iid AND j.synthesis_id=sid
          AND r.claim_generation=gen AND r.expires_at>clock_timestamp()
          AND r.content_sha256=encode(sha256(convert_to(r.payload,'UTF8')),'hex')
          AND r.payload::jsonb->>'input_sha256'=j.input_sha256
          AND r.payload::jsonb->>'model_id'=j.input_payload::jsonb->>'model_id'
          AND r.payload::jsonb->'source'->>'doi'=j.doi
          AND r.payload::jsonb->'source'->>'pmcid'=j.input_payload::jsonb->>'pmcid'
          AND o.status='COMPLETED' AND o.operation_type='research.europe-pmc.synthesis.v1'
          AND o.claim_generation=gen AND o.selection_generation=j.selection_generation
          AND o.result_ref='research-synthesis:'||sid::text||':'||gen::text
          AND research_synthesis_input_current(uid,iid,sid)
    )
$$;

-- An external-reference strategy with synthesis lineage must never fall
-- back to metadata alone when the synthesis source or approval is stale.
CREATE OR REPLACE FUNCTION external_strategy_references_current(uid uuid,iid uuid,sid uuid)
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
       AND ((NOT EXISTS (SELECT 1 FROM goal_strategy_synthesis_links l
                       WHERE l.strategy_id=sid AND l.user_id=uid AND l.instance_id=iid)
             AND NOT EXISTS (SELECT 1 FROM goal_strategies s JOIN events e
                 ON e.event_id=s.created_event_id AND e.user_id=s.user_id AND e.instance_id=s.instance_id
                 WHERE s.strategy_id=sid AND s.user_id=uid AND s.instance_id=iid
                   AND e.payload ? 'synthesis_id'))
            OR EXISTS (
                SELECT 1 FROM goal_strategy_synthesis_links l
                JOIN research_synthesis_jobs j ON j.synthesis_id=l.synthesis_id
                    AND j.user_id=l.user_id AND j.instance_id=l.instance_id
                JOIN research_synthesis_results r ON r.synthesis_id=l.synthesis_id
                    AND r.claim_generation=l.claim_generation
                    AND r.user_id=l.user_id AND r.instance_id=l.instance_id
                JOIN goal_strategy_external_sources x ON x.strategy_id=l.strategy_id
                    AND x.user_id=l.user_id AND x.instance_id=l.instance_id
                JOIN goal_strategy_research g ON g.strategy_id=l.strategy_id
                    AND g.user_id=l.user_id AND g.instance_id=l.instance_id
                JOIN goal_strategies s ON s.strategy_id=l.strategy_id
                    AND s.user_id=l.user_id AND s.instance_id=l.instance_id
                JOIN events e ON e.event_id=s.created_event_id
                    AND e.user_id=s.user_id AND e.instance_id=s.instance_id
                WHERE l.strategy_id=sid AND l.user_id=uid AND l.instance_id=iid
                    AND e.event_type='goal.strategy.proposed.v1' AND e.trust_level='AUTHENTICATED_USER'
                    AND e.payload->>'synthesis_id'=l.synthesis_id::text
                    AND e.payload->>'synthesis_generation'=l.claim_generation::text
                    AND e.payload->>'synthesis_sha256'=l.content_sha256
                    AND e.payload->>'approval_turn_id'=g.proposal_approval_turn_id::text
                    AND s.title=r.payload::jsonb->'synthesis'->'draft'->>'title'
                    AND s.approach=r.payload::jsonb->'synthesis'->'draft'->>'approach'
                    AND s.suitability_note=r.payload::jsonb->'synthesis'->'draft'->>'suitability_note'
                    AND g.limitations=r.payload::jsonb->'synthesis'->'draft'->>'limitations'
                    AND j.goal_version=g.goal_version
                    AND j.goal_id=x.goal_id AND j.research_id=x.research_id
                    AND j.reference_generation=x.claim_generation AND j.reference_ordinal=x.ordinal
                    AND j.reference_sha256=x.content_sha256 AND l.content_sha256=r.content_sha256
                    AND research_synthesis_result_current(uid,iid,l.synthesis_id,l.claim_generation)
                    AND r.payload::jsonb->'synthesis'->'draft'<>'null'::jsonb
            ))
$$;
