-- Task-derived fixed-provider research remains USER/P1, not a P2 grant.
CREATE TABLE goal_research_task_grants (
    research_id uuid PRIMARY KEY,
    task_id uuid NOT NULL UNIQUE,
    goal_id uuid NOT NULL,
    user_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    task_version bigint NOT NULL CHECK(task_version>=1),
    context_review text NOT NULL CHECK(char_length(context_review) BETWEEN 10 AND 600),
    FOREIGN KEY(research_id,goal_id,user_id,instance_id)
        REFERENCES external_strategy_research(research_id,goal_id,user_id,instance_id),
    FOREIGN KEY(task_id,goal_id,user_id,instance_id)
        REFERENCES goal_tasks(task_id,goal_id,user_id,instance_id)
);
CREATE TRIGGER immutable_goal_research_task_grant
    BEFORE UPDATE OR DELETE ON goal_research_task_grants
    FOR EACH ROW EXECUTE FUNCTION reject_procedure_history_mutation();

-- Legacy standalone research is unaffected. A Task-derived result stays
-- eligible only while its exact Task plan and grant are current.
CREATE FUNCTION goal_research_task_result_current(uid uuid,iid uuid,rid uuid)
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
                   AND t.status='PLANNED' AND t.version=g.task_version AND NOT t.suspended
                   AND workflow_task_plan_current(uid,iid,t.task_id)))
    )
$$;

CREATE OR REPLACE FUNCTION external_research_result_current(uid uuid,iid uuid,rid uuid,gen bigint)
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
          AND goal_research_task_result_current(uid,iid,rid)
    )
$$;
