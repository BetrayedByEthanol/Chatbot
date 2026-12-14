"""Selective foreground report capture and current reviewed learning retrieval.

No inferred completion, new approval route, model inference, scheduler or
second owner. An explicit root report can refer to an exact title/ID, or
reuse only the immediately preceding delivered report acknowledgement.
"""
from datetime import timedelta
from uuid import UUID,NAMESPACE_URL,uuid5

from .goal_contracts import RecordGoalEvidenceCommand
from .goal_state import _command_in_transaction,_record_goal_evidence_apply,_goal
from .goal_outcome import _goal_source_current
from .runtime import VersionConflict
from .workflow_evidence import lock_scope,source_current

_REPORT_KINDS={"REPORT_PROGRESS":"PROGRESS","REPORT_OBSTACLE":"OBSTACLE",
               "REPORT_SUCCESS":"SUCCESS_REPORTED"}
_COMMAND="goal.evidence.dialogue.v1"
_UNBOUND="I can't identify one current goal. Please use its exact title or ID."
_STALE="The goal or report evidence requires reassessment. No new report was recorded."
_ADVICE={
    "REVIEW_ALTERNATIVES":"Review alternatives before continuing this approach.",
    "DIAGNOSE_BARRIERS":"Identify the barrier before changing the approach.",
    "REVIEW_PROCEDURES":"Review the reported method difficulties before proposing any changes.",
    "COLLECT_EVIDENCE":"Collect more outcome evidence before deciding what to change.",
    "CONTINUE_OBSERVATION":"Continue observing outcomes without assuming the approach is effective.",
    "REVIEW_MORE_EVIDENCE":"Review more evidence before drawing a conclusion.",
    "REASSESS_EVIDENCE":"Reassess the evidence before relying on the approach.",
    "REVIEW_CANDIDATES":"Review the available strategy candidates.",
    "NO_ACTIVE_GOAL":"There is no active goal to change.",
}


def _ack(goal,kind):
    return (f"Recorded your {kind.lower().replace('_',' ')} report for goal '{goal['title']}'. "
            "This is user-reported evidence, not verified completion. No goal or task was marked complete.")


def _named(cur,actor,context,reference):
    try:
        identity=UUID(reference)
    except ValueError:
        identity=None
    cur.execute(
        """SELECT goal_id,version,title FROM goal_records
           WHERE user_id=%s AND instance_id=%s AND parent_goal_id IS NULL
             AND creation_authority='USER_APPROVED' AND status IN ('ACTIVE','ACHIEVED')
             AND ((%s::uuid IS NOT NULL AND goal_id=%s)
                  OR (%s::uuid IS NULL AND (lower(title)=lower(%s) OR lower(desired_outcome)=lower(%s))))
           ORDER BY goal_id LIMIT 2""",
        (actor.user_id,context.instance_id,identity,identity,identity,reference,reference))
    rows=cur.fetchall()
    return rows[0] if len(rows)==1 else None


def _adjacent_report(cur,actor,context):
    cur.execute(
        """SELECT e.goal_id,e.evidence_id,e.goal_version AS version,e.source_turn_id,e.evidence_kind,
                  g.title,r.response_id,r.response_text
           FROM conversation_turns t
           JOIN conversation_turns p ON p.conversation_id=t.conversation_id
             AND p.user_id=t.user_id AND p.instance_id=t.instance_id
             AND p.sequence=t.sequence-1 AND p.selection_generation=t.selection_generation
           JOIN conversation_responses r ON r.turn_id=p.turn_id AND r.conversation_id=p.conversation_id
             AND r.user_id=p.user_id AND r.instance_id=p.instance_id
             AND r.selection_generation=t.selection_generation
           JOIN goal_evidence e ON e.source_turn_id=p.turn_id AND e.source_conversation_id=p.conversation_id
             AND e.user_id=p.user_id AND e.instance_id=p.instance_id
           JOIN goal_records g ON g.goal_id=e.goal_id AND g.user_id=e.user_id AND g.instance_id=e.instance_id
           JOIN events ev ON ev.event_id=e.event_id AND ev.user_id=e.user_id AND ev.instance_id=e.instance_id
           JOIN command_receipts c ON c.event_id=ev.event_id AND c.user_id=ev.user_id
             AND c.instance_id=ev.instance_id AND c.command_type=%s
           WHERE t.turn_id=%s AND t.user_id=%s AND t.instance_id=%s
             AND t.conversation_id=%s AND t.selection_generation=%s AND t.status='PENDING'
             AND NOT (ev.payload ? 'context_reference_evidence_id')
             AND g.version=e.goal_version AND g.parent_goal_id IS NULL
             AND g.creation_authority='USER_APPROVED' AND g.status IN ('ACTIVE','ACHIEVED')
             AND r.delivery_status='DELIVERED' AND r.delivered_at<=t.created_at
             AND t.created_at<=r.delivered_at+interval '1 day'
             AND response_lineage_current(r.response_id,r.user_id,r.instance_id)
             AND workflow_source_current(e.user_id,e.instance_id,e.source_conversation_id,e.source_turn_id,NULL)
             AND goal_evidence_current(e.user_id,e.instance_id,e.goal_id,ARRAY[e.evidence_id])
             AND NOT EXISTS(SELECT 1 FROM conversation_assistant_followups f
                WHERE f.user_id=t.user_id AND f.instance_id=t.instance_id AND f.conversation_id=t.conversation_id
                  AND f.delivered_at>r.delivered_at AND f.delivered_at<=t.created_at)
           ORDER BY e.evidence_id LIMIT 2""",
        (_COMMAND,context.turn_id,actor.user_id,context.instance_id,context.conversation_id,
         context.selection_generation))
    rows=cur.fetchall()
    if len(rows)!=1 or rows[0]["response_text"]!=_ack(rows[0],rows[0]["evidence_kind"]):
        return None
    return rows[0]


def _prior_current(cur,actor,context,target):
    if "source_turn_id" not in target:
        return True
    cur.execute("SELECT response_lineage_current(%s,%s,%s) AS eligible",
                (target["response_id"],actor.user_id,context.instance_id))
    return (cur.fetchone()["eligible"] and source_current(cur,actor.user_id,context.instance_id,
                   context.conversation_id,target["source_turn_id"]))


def apply_outcome_dialogue(cur,actor,context,scoped,action):
    target=(_named(cur,actor,context,action.reference) if action.reference is not None
            else _adjacent_report(cur,actor,context))
    if target is None:
        return _UNBOUND,False
    if action.kind=="RESEARCH_PROPOSAL":
        from .goal_research_proposal import read_proposal_in_transaction,proposal_reply
        try:
            with cur.connection.transaction():
                view=read_proposal_in_transaction(cur,actor,context.instance_id,target["goal_id"])
                if (view.goal_version!=target["version"] or not source_current(cur,actor.user_id,
                        context.instance_id,context.conversation_id,context.turn_id)):
                    raise VersionConflict("research proposal source changed")
                return proposal_reply(view),True
        except VersionConflict:
            return "The research proposal needs reassessment. No Task or external request was created.",False
    if action.kind in ("LEARNING_RECALL","LEARNING_SUPPORT"):
        support=action.kind=="LEARNING_SUPPORT"
        from .goal_learning import read_latest_dialogue_learning
        try:
            with cur.connection.transaction():
                view=read_latest_dialogue_learning(cur,actor,context.instance_id,target["goal_id"])
                if view is None:
                    if support:
                        return "What has been getting in the way? We can review your experience before changing the approach.",False
                    return "There is no accepted learning review for that goal yet. We can review your reported outcomes first.",False
                if view.snapshot.goal_version!=target["version"] or not _prior_current(cur,actor,context,target):
                    raise VersionConflict("learning reference changed")
                if not source_current(cur,actor.user_id,context.instance_id,context.conversation_id,context.turn_id):
                    raise VersionConflict("learning request source changed")
                if support and view.accepted_recommendation not in (
                        "REVIEW_ALTERNATIVES","DIAGNOSE_BARRIERS","REVIEW_PROCEDURES"):
                    return "What has been getting in the way? I won't assume that continuing the same approach will help.",False
                recommendation=_ADVICE[view.accepted_recommendation]
                prefix="The current accepted learning review recommends: "
                if view.snapshot.coverage is not None:
                    prefix="The current accepted review covers only a limited evidence window: "
                return prefix+recommendation+(" What has been getting in the way?" if support else "")+" No strategy or procedure has been changed.",True
        except VersionConflict:
            return ("The latest learning review requires reassessment. I won't reuse its recommendation."
                    +(" What has been getting in the way?" if support else "")),False
    kind=_REPORT_KINDS[action.kind]
    try:
        with cur.connection.transaction():
            goal=_goal(cur,actor,context.instance_id,target["goal_id"])
            if goal["version"]!=target["version"] or not _goal_source_current(cur,goal):
                raise VersionConflict("goal reference changed")
            command=RecordGoalEvidenceCommand(instance_id=context.instance_id,
                expected_generation=context.selection_generation,
                idempotency_key=f"goal-dialogue-report:{context.turn_id}",
                conversation_id=context.conversation_id,evidence_turn_id=context.turn_id,
                evidence_quote=scoped["input_text"],goal_id=goal["goal_id"],
                expected_goal_version=goal["version"],evidence_kind=kind,
                evidence_id=uuid5(NAMESPACE_URL,f"persona-agent/goal-dialogue-report/{context.turn_id}"))
            _command_in_transaction(cur,actor,command,_COMMAND,
                lambda c,a,cmd,receipt:_record_goal_evidence_apply(c,a,cmd,receipt,
                    reference_evidence_id=target.get("evidence_id")))
            # The Goal owner has taken its late Memory fence. Revalidate
            # origin and deictic referent without taking another owner lock.
            cur.execute("SELECT goal_evidence_current(%s,%s,%s,ARRAY[%s]::uuid[]) AS eligible",
                        (actor.user_id,context.instance_id,goal["goal_id"],command.evidence_id))
            if (not cur.fetchone()["eligible"] or not _goal_source_current(cur,goal)
                    or not _prior_current(cur,actor,context,target)):
                raise VersionConflict("goal report source changed")
            return _ack(goal,kind),True
    except VersionConflict:
        return _STALE,False
