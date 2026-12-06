-- Contextual reports retain a bounded immutable reference in their owner
-- event payload. Legacy events have no such key and keep their old semantics.
-- A contextual Goal report may refer only to a directly named report.
CREATE FUNCTION goal_report_reference_current(uid uuid,iid uuid,gid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM goal_evidence e JOIN events ev
          ON ev.event_id=e.event_id AND ev.user_id=e.user_id AND ev.instance_id=e.instance_id
        WHERE e.user_id=uid AND e.instance_id=iid AND e.goal_id=gid AND e.evidence_id=eid
          AND (NOT (ev.payload ? 'context_reference_evidence_id') OR EXISTS (
              SELECT 1 FROM goal_evidence p JOIN events pe
                ON pe.event_id=p.event_id AND pe.user_id=p.user_id AND pe.instance_id=p.instance_id
              JOIN conversation_turns pt ON pt.turn_id=p.source_turn_id
                AND pt.conversation_id=p.source_conversation_id AND pt.user_id=p.user_id AND pt.instance_id=p.instance_id
              JOIN conversation_turns t ON t.turn_id=e.source_turn_id
                AND t.conversation_id=e.source_conversation_id AND t.user_id=e.user_id AND t.instance_id=e.instance_id
              JOIN conversation_responses r ON r.turn_id=pt.turn_id AND r.conversation_id=pt.conversation_id
                AND r.user_id=pt.user_id AND r.instance_id=pt.instance_id
              JOIN command_receipts c ON c.event_id=pe.event_id AND c.user_id=p.user_id
                AND c.instance_id=p.instance_id AND c.command_type='goal.evidence.dialogue.v1'
              WHERE p.goal_id=gid AND p.user_id=uid AND p.instance_id=iid
                AND p.evidence_id::text=ev.payload->>'context_reference_evidence_id'
                AND NOT (pe.payload ? 'context_reference_evidence_id')
                AND pe.event_type='goal.evidence.recorded.v1' AND pe.trust_level='AUTHENTICATED_USER'
                AND p.goal_version+1=e.goal_version AND pt.conversation_id=t.conversation_id
                AND pt.sequence+1=t.sequence AND pt.selection_generation=t.selection_generation
                AND r.selection_generation=t.selection_generation AND r.delivery_status='DELIVERED'
                AND r.delivered_at<=t.created_at AND t.created_at<=r.delivered_at+interval '1 day'
                AND workflow_source_current(uid,iid,p.source_conversation_id,p.source_turn_id,NULL)
                AND workflow_source_current(uid,iid,e.source_conversation_id,e.source_turn_id,NULL)
          ))
    )
$$;

CREATE OR REPLACE FUNCTION goal_evidence_current(uid uuid,iid uuid,gid uuid,eids uuid[])
RETURNS boolean LANGUAGE sql AS $$
    SELECT cardinality(eids)=(SELECT count(*) FROM goal_evidence e
      WHERE e.user_id=uid AND e.instance_id=iid AND e.goal_id=gid
        AND e.evidence_id=ANY(eids)
        AND dialogue_turn_current(e.user_id,e.instance_id,e.source_conversation_id,e.source_turn_id)
        AND goal_report_reference_current(uid,iid,gid,e.evidence_id))
$$;

-- Bind a short report to the exact previously delivered guidance, not a
-- semantic guess. Subsequent unrelated Memory revisions are not a reason to
-- withdraw the referent; its exact user source and raw dependencies are.
CREATE FUNCTION workflow_step_context_current(uid uuid,iid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_run_step_events e JOIN events ev
          ON ev.event_id=e.event_id AND ev.user_id=e.user_id AND ev.instance_id=e.instance_id
        WHERE e.user_id=uid AND e.instance_id=iid AND e.step_event_id=eid
          AND (NOT (ev.payload ? 'context_reference_response_id') OR EXISTS (
              SELECT 1 FROM procedure_guidance_responses g
              JOIN conversation_responses r ON r.response_id=g.response_id AND r.user_id=g.user_id
                AND r.instance_id=g.instance_id AND r.conversation_id=g.conversation_id AND r.turn_id=g.turn_id
              JOIN conversation_turns p ON p.turn_id=g.turn_id AND p.conversation_id=g.conversation_id
                AND p.user_id=g.user_id AND p.instance_id=g.instance_id
              JOIN conversation_turns t ON t.turn_id=e.source_turn_id AND t.conversation_id=e.source_conversation_id
                AND t.user_id=e.user_id AND t.instance_id=e.instance_id
              WHERE g.response_id::text=ev.payload->>'context_reference_response_id'
                AND g.user_id=uid AND g.instance_id=iid AND g.run_id=e.run_id AND g.step_id=e.step_id
                AND g.run_version+1=e.run_version AND g.step_version+1=e.step_version
                AND g.kind IN ('GUIDE','DIAGNOSIS') AND g.bound_at IS NOT NULL AND g.bound_at<=t.created_at
                AND p.conversation_id=t.conversation_id AND p.sequence+1=t.sequence
                AND p.selection_generation=t.selection_generation AND r.selection_generation=t.selection_generation
                AND r.delivery_status='DELIVERED' AND r.delivered_at<=t.created_at
                AND t.created_at<=r.delivered_at+interval '1 day'
                AND workflow_source_current(uid,iid,p.conversation_id,p.turn_id,NULL)
                AND response_raw_lineage_current(r.response_id,uid,iid)
          ))
    )
$$;

CREATE OR REPLACE FUNCTION workflow_step_event_current(uid uuid,iid uuid,eid uuid)
RETURNS boolean LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM procedure_run_step_events e
        WHERE e.step_event_id=eid AND e.user_id=uid AND e.instance_id=iid
          AND workflow_source_current(uid,iid,e.source_conversation_id,e.source_turn_id,e.approval_turn_id)
          AND workflow_step_context_current(uid,iid,e.step_event_id)
          AND NOT EXISTS (
              SELECT 1 FROM procedure_run_step_events newer
              WHERE newer.run_id=e.run_id AND newer.step_id=e.step_id
                AND newer.user_id=uid AND newer.instance_id=iid
                AND newer.step_version>e.step_version AND newer.kind='CORRECTED')
          AND (CASE
              WHEN e.kind='USER_CONFIRMED' OR
                   (e.kind='INSTRUCTION_DELIVERED' AND e.new_status<>'INSTRUCTED')
              THEN COALESCE((
                  SELECT workflow_source_current(uid,iid,prior.source_conversation_id,
                                                 prior.source_turn_id,prior.approval_turn_id)
                         AND workflow_step_context_current(uid,iid,prior.step_event_id)
                         AND prior.new_status=CASE WHEN e.kind='USER_CONFIRMED'
                                             THEN 'USER_REPORTED_DONE' ELSE e.new_status END
                  FROM procedure_run_step_events prior
                  WHERE prior.run_id=e.run_id AND prior.step_id=e.step_id
                    AND prior.user_id=uid AND prior.instance_id=iid
                    AND prior.step_version<e.step_version AND prior.kind<>'INSTRUCTION_DELIVERED'
                  ORDER BY prior.step_version DESC LIMIT 1
              ),false)
              ELSE true END)
          AND NOT EXISTS (
              SELECT 1 FROM procedure_agent_operation_authorizations a
              WHERE a.result_event_id=e.event_id AND a.user_id=uid AND a.instance_id=iid
                AND NOT workflow_agent_grant_current(uid,iid,a.operation_id))
    )
$$;
