-- P3-F1.2b: common completion identity, preserving existing USER IDs.
ALTER TABLE goal_tasks DROP CONSTRAINT goal_tasks_status_check;
ALTER TABLE goal_tasks ADD CONSTRAINT goal_tasks_status_check
    CHECK(status IN ('PLANNED','USER_REPORTED_DONE','USER_CONFIRMED',
                     'NEEDS_REVIEW','CANCELLED','AGENT_VERIFIED'));
ALTER TABLE goal_tasks ADD CONSTRAINT goal_tasks_agent_verified_check
    CHECK(status<>'AGENT_VERIFIED' OR
          (executor='AGENT' AND evidence_policy='OPERATION_RESULT' AND NOT exclusive_only));

CREATE TABLE task_completion_identities (
    completion_id uuid PRIMARY KEY,
    task_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    task_version bigint NOT NULL CHECK(task_version>=2),
    kind text NOT NULL CHECK(kind IN ('USER_CONFIRMED','AGENT_VERIFIED')),
    UNIQUE(completion_id,task_id,user_id,instance_id),
    UNIQUE(task_id,task_version),
    FOREIGN KEY(task_id,user_id,instance_id)
        REFERENCES goal_tasks(task_id,user_id,instance_id)
);
INSERT INTO task_completion_identities
    (completion_id,task_id,user_id,instance_id,task_version,kind)
SELECT confirmation_id,task_id,user_id,instance_id,task_version,'USER_CONFIRMED'
FROM task_user_confirmations;

-- Preserve existing snapshot rows and column names (legacy names now
-- denote either evidence kind); replace both scoped FK targets atomically.
DO $$
DECLARE item record; n integer := 0;
BEGIN
    FOR item IN SELECT conname FROM pg_constraint
        WHERE conrelid='task_confirmation_prerequisites'::regclass
          AND confrelid='task_user_confirmations'::regclass AND contype='f'
    LOOP
        EXECUTE format('ALTER TABLE task_confirmation_prerequisites DROP CONSTRAINT %I',item.conname);
        n := n+1;
    END LOOP;
    IF n<>2 THEN RAISE EXCEPTION 'expected two legacy confirmation snapshot FKs'; END IF;
END $$;
ALTER TABLE task_confirmation_prerequisites
    ADD CONSTRAINT task_snapshot_completion_fk
    FOREIGN KEY(confirmation_id,task_id,user_id,instance_id)
    REFERENCES task_completion_identities(completion_id,task_id,user_id,instance_id),
    ADD CONSTRAINT task_snapshot_predecessor_fk
    FOREIGN KEY(prerequisite_confirmation_id,prerequisite_task_id,user_id,instance_id)
    REFERENCES task_completion_identities(completion_id,task_id,user_id,instance_id);

CREATE TABLE task_agent_completions (
    completion_id uuid PRIMARY KEY,
    task_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    task_version bigint NOT NULL CHECK(task_version>=2),
    operation_id uuid NOT NULL UNIQUE,
    operation_version bigint NOT NULL CHECK(operation_version>=0),
    claim_generation bigint NOT NULL CHECK(claim_generation>=1),
    run_id uuid NOT NULL,
    run_version bigint NOT NULL CHECK(run_version>=1),
    step_id text NOT NULL,
    step_event_id uuid NOT NULL,
    step_version bigint NOT NULL CHECK(step_version>=2),
    selection_generation bigint NOT NULL CHECK(selection_generation>=1),
    memory_revision bigint NOT NULL CHECK(memory_revision>=0),
    criterion_sha256 text NOT NULL CHECK(criterion_sha256 ~ '^[0-9a-f]{64}$'),
    result_sha256 text NOT NULL CHECK(result_sha256 ~ '^[0-9a-f]{64}$'),
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(completion_id,task_id,user_id,instance_id),
    FOREIGN KEY(task_id,goal_id,user_id,instance_id)
        REFERENCES goal_tasks(task_id,goal_id,user_id,instance_id),
    FOREIGN KEY(operation_id,claim_generation)
        REFERENCES procedure_agent_operation_results(operation_id,claim_generation),
    FOREIGN KEY(run_id,step_id,user_id,instance_id)
        REFERENCES procedure_run_steps(run_id,step_id,user_id,instance_id),
    FOREIGN KEY(step_event_id,run_id,step_id)
        REFERENCES procedure_run_step_events(step_event_id,run_id,step_id),
    FOREIGN KEY(event_id,user_id,instance_id)
        REFERENCES events(event_id,user_id,instance_id)
);

CREATE FUNCTION register_task_completion_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME='task_user_confirmations' THEN
        INSERT INTO task_completion_identities VALUES
            (NEW.confirmation_id,NEW.task_id,NEW.user_id,NEW.instance_id,NEW.task_version,'USER_CONFIRMED');
    ELSE
        INSERT INTO task_completion_identities VALUES
            (NEW.completion_id,NEW.task_id,NEW.user_id,NEW.instance_id,NEW.task_version,'AGENT_VERIFIED');
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER register_user_completion_identity
    AFTER INSERT ON task_user_confirmations
    FOR EACH ROW EXECUTE FUNCTION register_task_completion_identity();
CREATE TRIGGER register_agent_completion_identity
    AFTER INSERT ON task_agent_completions
    FOR EACH ROW EXECUTE FUNCTION register_task_completion_identity();
CREATE TRIGGER immutable_task_completion_identity
    BEFORE UPDATE OR DELETE ON task_completion_identities
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();
CREATE TRIGGER immutable_agent_task_completion
    BEFORE UPDATE OR DELETE ON task_agent_completions
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();

CREATE TABLE task_agent_completion_reopenings (
    correction_id uuid PRIMARY KEY,
    completion_id uuid NOT NULL UNIQUE,
    task_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    task_version bigint NOT NULL CHECK(task_version>=3),
    reason text NOT NULL CHECK(char_length(reason) BETWEEN 10 AND 800),
    source_conversation_id uuid NOT NULL,
    source_turn_id uuid NOT NULL,
    approval_turn_id uuid NOT NULL,
    event_id uuid NOT NULL UNIQUE,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(task_id,task_version),
    FOREIGN KEY(completion_id,task_id,user_id,instance_id)
        REFERENCES task_agent_completions(completion_id,task_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,source_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(source_conversation_id,approval_turn_id,user_id,instance_id)
        REFERENCES conversation_turns(conversation_id,turn_id,user_id,instance_id),
    FOREIGN KEY(event_id,user_id,instance_id) REFERENCES events(event_id,user_id,instance_id)
);
CREATE TRIGGER immutable_agent_task_reopening
    BEFORE UPDATE OR DELETE ON task_agent_completion_reopenings
    FOR EACH ROW EXECUTE FUNCTION reject_task_evidence_mutation();

-- Local eligibility only. The Task DAG projection separately checks every
-- pinned direct/transitive completion identity; never recursively call it here.
-- A pause/finish/thread link after acceptance is not a correction of a result.
CREATE FUNCTION workflow_agent_task_completion_current(uid uuid,iid uuid,cid uuid)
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
    )
$$;
