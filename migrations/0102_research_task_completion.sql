-- P3-F7.5b: a separate registered research evidence type under the common
-- completion identity. No nullable ProcedureRun evidence or fake step.
CREATE TABLE task_research_completions (
    completion_id uuid PRIMARY KEY,
    task_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    task_version bigint NOT NULL CHECK(task_version>=2),
    operation_id uuid NOT NULL UNIQUE,
    operation_version bigint NOT NULL CHECK(operation_version>=0),
    claim_generation bigint NOT NULL CHECK(claim_generation>=1),
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    memory_revision bigint NOT NULL CHECK(memory_revision>=0),
    criterion_sha256 text NOT NULL CHECK(criterion_sha256 ~ '^[0-9a-f]{64}$'),
    result_sha256 text NOT NULL CHECK(result_sha256 ~ '^[0-9a-f]{64}$'),
    query_sha256 text NOT NULL CHECK(query_sha256 ~ '^[0-9a-f]{64}$'),
    reference_count integer NOT NULL CHECK(reference_count BETWEEN 1 AND 4),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(task_id,goal_id,user_id,instance_id)
        REFERENCES goal_tasks(task_id,goal_id,user_id,instance_id),
    FOREIGN KEY(operation_id) REFERENCES goal_research_task_grants(research_id),
    FOREIGN KEY(operation_id,claim_generation,user_id,instance_id)
        REFERENCES external_strategy_research_results(research_id,claim_generation,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER register_research_completion_identity
    AFTER INSERT ON task_research_completions
    FOR EACH ROW EXECUTE FUNCTION register_task_completion_identity();
CREATE TRIGGER immutable_research_task_completion
    BEFORE UPDATE OR DELETE ON task_research_completions
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();

-- Reopening applies to either registered AGENT completion kind; retain
-- every existing historical reopening and forbid USER confirmation targets.
DO $$
DECLARE item record; n integer := 0;
BEGIN
    FOR item IN SELECT conname FROM pg_constraint
        WHERE conrelid='task_agent_completion_reopenings'::regclass
          AND confrelid='task_agent_completions'::regclass AND contype='f'
    LOOP
        EXECUTE format('ALTER TABLE task_agent_completion_reopenings DROP CONSTRAINT %I',item.conname);
        n := n+1;
    END LOOP;
    IF n<>1 THEN RAISE EXCEPTION 'expected one legacy agent reopening FK'; END IF;
END $$;
ALTER TABLE task_completion_identities ADD CONSTRAINT task_completion_identity_kind_unique
    UNIQUE(completion_id,task_id,user_id,instance_id,kind);
ALTER TABLE task_agent_completion_reopenings
    ADD COLUMN completion_kind text GENERATED ALWAYS AS ('AGENT_VERIFIED'::text) STORED,
    ADD CONSTRAINT agent_reopening_identity_fk
        FOREIGN KEY(completion_id,task_id,user_id,instance_id,completion_kind)
        REFERENCES task_completion_identities(completion_id,task_id,user_id,instance_id,kind);

-- Only an explicitly reopened exact verified version can receive another
-- grant, enforced by the Task stage owner. Each individual grant is immutable.
ALTER TABLE goal_research_task_grants DROP CONSTRAINT goal_research_task_grants_task_id_key;
ALTER TABLE goal_research_task_grants ADD CONSTRAINT research_task_version_unique UNIQUE(task_id,task_version);

-- A renewed grant is valid only with the exact current correction of the
-- preceding completed attempt. The first grant requires no correction.
CREATE FUNCTION research_task_reopened_version_current(uid uuid,iid uuid,tid uuid,ver bigint)
RETURNS boolean LANGUAGE sql AS $$
    WITH prior AS (
        SELECT research_id FROM goal_research_task_grants
        WHERE task_id=tid AND user_id=uid AND instance_id=iid AND task_version<ver
        ORDER BY task_version DESC LIMIT 1
    )
    SELECT NOT EXISTS(SELECT 1 FROM prior)
       OR EXISTS (
           SELECT 1 FROM prior p
           JOIN task_research_completions c ON c.operation_id=p.research_id
             AND c.task_id=tid AND c.user_id=uid AND c.instance_id=iid
           JOIN task_agent_completion_reopenings x ON x.completion_id=c.completion_id
             AND x.task_id=c.task_id AND x.user_id=c.user_id AND x.instance_id=c.instance_id
           WHERE x.task_version=ver
             AND workflow_source_current(uid,iid,x.source_conversation_id,x.source_turn_id,x.approval_turn_id)
       )
$$;

-- Nonrecursive structural check. Used by the reference result predicate
-- after a Task's status/version changes at acceptance. Do not call the
-- external result predicate here: it calls this function in turn.
CREATE FUNCTION research_task_completion_binding_current(uid uuid,iid uuid,cid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM task_research_completions c
        JOIN task_completion_identities identity ON identity.completion_id=c.completion_id
          AND identity.task_id=c.task_id AND identity.user_id=c.user_id AND identity.instance_id=c.instance_id
        JOIN goal_tasks t ON t.task_id=c.task_id AND t.goal_id=c.goal_id
          AND t.user_id=c.user_id AND t.instance_id=c.instance_id
        JOIN goal_research_task_grants g ON g.research_id=c.operation_id AND g.task_id=c.task_id
          AND g.goal_id=c.goal_id AND g.user_id=c.user_id AND g.instance_id=c.instance_id
        JOIN external_strategy_research j ON j.research_id=g.research_id AND j.goal_id=g.goal_id
          AND j.user_id=g.user_id AND j.instance_id=g.instance_id
        JOIN operations o ON o.operation_id=c.operation_id AND o.task_id=c.task_id
          AND o.user_id=c.user_id AND o.instance_id=c.instance_id
        JOIN external_strategy_research_results r ON r.research_id=c.operation_id
          AND r.claim_generation=c.claim_generation AND r.user_id=c.user_id AND r.instance_id=c.instance_id
        JOIN events e ON e.event_id=c.event_id AND e.user_id=c.user_id AND e.instance_id=c.instance_id
        WHERE c.completion_id=cid AND c.user_id=uid AND c.instance_id=iid
          AND identity.kind='AGENT_VERIFIED' AND identity.task_version=c.task_version
          AND t.status='AGENT_VERIFIED' AND t.version=c.task_version AND NOT t.suspended
          AND t.executor='AGENT' AND t.evidence_policy='OPERATION_RESULT'
          AND t.capability='research.crossref.v1'
          AND t.title='Discover external strategy references'
          AND t.action_description='Discover Crossref bibliographic references for: '||j.query
          AND t.completion_criterion='Retrieve at least one current Crossref bibliographic reference for the approved query.'
          AND t.evidence_requirement='Exact completed research attempt with current source and approval; metadata only.'
          AND g.task_version=c.task_version-1
          AND o.status='COMPLETED' AND o.effect_status='CONFIRMED' AND o.effect_class='READ_ONLY'
          AND o.operation_type='research.crossref.v1' AND o.origin='USER' AND o.priority_class='P1'
          AND o.execution_policy='FOREGROUND_ASYNC' AND o.version=c.operation_version
          AND o.claim_generation=c.claim_generation AND o.selection_generation=c.selection_generation
          AND j.selection_generation=c.selection_generation
          AND o.input_versions=jsonb_build_object('task',g.task_version)
          AND o.result_ref='external-research:'||c.operation_id::text||':'||c.claim_generation::text
          AND c.criterion_sha256=encode(sha256(convert_to(t.completion_criterion,'UTF8')),'hex')
          AND c.query_sha256=encode(sha256(convert_to(j.query,'UTF8')),'hex')
          AND c.result_sha256=r.content_sha256 AND c.reference_count=jsonb_array_length(r.payload::jsonb)
          AND e.event_type='goal.task.agent_verified.v1' AND e.trust_level='TRUSTED_PLATFORM'
          AND e.payload->>'criterion_kind'='CROSSREF_REFERENCES_V1'
          AND e.payload->>'completion_id'=c.completion_id::text AND e.payload->>'task_id'=c.task_id::text
          AND e.payload->>'operation_id'=c.operation_id::text AND e.payload->>'task_version'=c.task_version::text
          AND e.payload->>'claim_generation'=c.claim_generation::text
          AND e.payload->>'criterion_sha256'=c.criterion_sha256 AND e.payload->>'result_sha256'=c.result_sha256
          AND e.payload->>'query_sha256'=c.query_sha256 AND e.payload->>'reference_count'=c.reference_count::text
          AND NOT EXISTS(SELECT 1 FROM task_agent_completion_reopenings x WHERE x.completion_id=c.completion_id)
    )
$$;

CREATE OR REPLACE FUNCTION goal_research_task_result_current(uid uuid,iid uuid,rid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM external_strategy_research j
        JOIN operations o ON o.operation_id=j.research_id AND o.user_id=j.user_id AND o.instance_id=j.instance_id
        JOIN events e ON e.event_id=j.event_id AND e.user_id=j.user_id AND e.instance_id=j.instance_id
        LEFT JOIN goal_research_task_grants g ON g.research_id=j.research_id
            AND g.user_id=j.user_id AND g.instance_id=j.instance_id
        LEFT JOIN goal_tasks t ON t.task_id=g.task_id AND t.user_id=g.user_id AND t.instance_id=g.instance_id
            AND t.goal_id=g.goal_id
        WHERE j.research_id=rid AND j.user_id=uid AND j.instance_id=iid
          AND ((g.research_id IS NULL AND o.task_id IS NULL AND NOT (e.payload ? 'task_id'))
               OR (g.research_id IS NOT NULL AND o.task_id=g.task_id AND o.input_versions=jsonb_build_object('task',g.task_version)
                   AND e.payload->>'task_id'=g.task_id::text AND e.payload->>'task_version'=g.task_version::text
                   AND e.payload->>'context_review_sha256'=encode(sha256(convert_to(g.context_review,'UTF8')),'hex')
                   AND NOT t.suspended
                   AND research_task_reopened_version_current(uid,iid,t.task_id,g.task_version)
                   AND ((t.status='PLANNED' AND t.version=g.task_version)
                       OR EXISTS(SELECT 1 FROM task_research_completions c
                          WHERE c.operation_id=rid AND c.task_id=t.task_id AND c.user_id=uid AND c.instance_id=iid
                            AND research_task_completion_binding_current(uid,iid,c.completion_id)))
                   AND workflow_task_plan_current(uid,iid,t.task_id)))
    )
$$;

CREATE FUNCTION workflow_research_task_completion_current(uid uuid,iid uuid,cid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM task_research_completions c
        WHERE c.completion_id=cid AND c.user_id=uid AND c.instance_id=iid
          AND research_task_completion_binding_current(uid,iid,cid)
          AND external_research_result_current(uid,iid,c.operation_id,c.claim_generation)
    )
$$;

CREATE OR REPLACE FUNCTION workflow_agent_task_completion_current(uid uuid,iid uuid,cid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM task_agent_completions c
        JOIN goal_tasks t ON t.task_id=c.task_id AND t.goal_id=c.goal_id
          AND t.user_id=c.user_id AND t.instance_id=c.instance_id
        JOIN operations o ON o.operation_id=c.operation_id AND o.task_id=c.task_id
          AND o.user_id=c.user_id AND o.instance_id=c.instance_id
        JOIN procedure_agent_operation_authorizations a ON a.operation_id=c.operation_id
          AND a.user_id=c.user_id AND a.instance_id=c.instance_id AND a.task_id=c.task_id
          AND a.run_id=c.run_id AND a.step_id=c.step_id
        JOIN procedure_runs r ON r.run_id=c.run_id AND r.task_id=c.task_id
          AND r.user_id=c.user_id AND r.instance_id=c.instance_id
        JOIN procedure_run_steps s ON s.run_id=c.run_id AND s.step_id=c.step_id
          AND s.user_id=c.user_id AND s.instance_id=c.instance_id
        JOIN procedure_run_step_events se ON se.step_event_id=c.step_event_id
          AND se.run_id=c.run_id AND se.step_id=c.step_id AND se.user_id=c.user_id
          AND se.instance_id=c.instance_id
        JOIN events e ON e.event_id=se.event_id AND e.user_id=c.user_id AND e.instance_id=c.instance_id
        JOIN procedure_agent_operation_results result ON result.operation_id=c.operation_id
          AND result.claim_generation=c.claim_generation
        JOIN events accepted ON accepted.event_id=c.event_id AND accepted.user_id=c.user_id
          AND accepted.instance_id=c.instance_id
        WHERE c.completion_id=cid AND c.user_id=uid AND c.instance_id=iid
          AND t.status='AGENT_VERIFIED' AND t.version=c.task_version
          AND t.executor='AGENT' AND t.evidence_policy='OPERATION_RESULT'
          AND t.capability='text.statistics.v1'
          AND o.status='COMPLETED' AND o.effect_status='CONFIRMED' AND o.effect_class='READ_ONLY'
          AND o.operation_type='procedure.agent.text.statistics.v1'
          AND o.version=c.operation_version AND o.claim_generation=c.claim_generation
          AND o.result_ref='procedure-result:'||c.operation_id::text||':'||c.claim_generation::text
          AND a.state='RECONCILED' AND a.capability=t.capability
          AND a.task_version=c.task_version-1 AND a.selection_generation=o.selection_generation
          AND o.input_versions=jsonb_build_object('task',a.task_version,
                'procedure_run',a.run_version,'procedure_step',a.step_version)
          AND a.result_event_id=se.event_id
          AND r.status IN ('ACTIVE','PAUSED','USER_CONFIRMED') AND r.version>=c.run_version
          AND s.executor='AGENT' AND s.capability=t.capability AND s.status='VERIFIED'
          AND s.version=c.step_version AND s.version=a.step_version+1
          AND s.last_step_event_id=c.step_event_id
          AND se.kind='VERIFIED' AND se.new_status='VERIFIED'
          AND se.step_version=c.step_version AND se.run_version=a.run_version+1
          AND c.run_version>=se.run_version
          AND e.event_type='procedure.agent.result_accepted.v1' AND e.trust_level='TRUSTED_PLATFORM'
          AND e.payload->>'operation_id'=c.operation_id::text
          AND e.payload->>'run_id'=c.run_id::text AND e.payload->>'step_id'=c.step_id
          AND e.payload->>'step_event_id'=c.step_event_id::text
          AND e.payload->>'claim_generation'=c.claim_generation::text
          AND e.payload->>'result_ref'=o.result_ref AND e.payload->>'status'='VERIFIED'
          AND accepted.event_type='goal.task.agent_verified.v1'
          AND accepted.trust_level='TRUSTED_PLATFORM'
          AND accepted.payload->>'completion_id'=c.completion_id::text
          AND accepted.payload->>'task_id'=c.task_id::text
          AND t.completion_criterion='Return exact text.statistics.v1 output with max_words='||
                a.max_words::text||' for the following input:'||chr(10)||s.instruction
          AND c.criterion_sha256=encode(sha256(convert_to(t.completion_criterion,'UTF8')),'hex')
          AND c.result_sha256=encode(sha256(convert_to(result.result_text,'UTF8')),'hex')
          AND workflow_task_plan_current(uid,iid,c.task_id)
          AND workflow_agent_grant_current(uid,iid,c.operation_id)
          AND workflow_run_current(uid,iid,c.run_id)
          AND workflow_step_event_current(uid,iid,c.step_event_id)
          AND NOT EXISTS (SELECT 1 FROM task_agent_completion_reopenings x
                          WHERE x.completion_id=c.completion_id)
    ) OR workflow_research_task_completion_current(uid,iid,cid)
$$;
