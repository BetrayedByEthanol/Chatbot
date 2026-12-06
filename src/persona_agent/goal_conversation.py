"""Goal-owned conversational candidate lifecycle.

Called only inside the authenticated Conversation ingress/response transaction.
Candidate rows are not goal_records and cannot authorize decomposition, tasks
or operations. The exact delivered proposal and separate user approval are
rechecked at the existing Goal command boundary.
"""
import json
from uuid import NAMESPACE_URL,uuid5

from .goal_contracts import CreateGoalCommand
from .goal_conversation_contracts import parse_goal_dialogue,APPROVE,REJECT,GoalDraft,MAX_RELATED_GOALS
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import source_current,lock_scope

NO_PENDING="There is no current goal proposal to confirm. Please state the goal again."
MAX_REVISIONS=12


def render_candidate(row):
    outcome=row["desired_outcome"]
    criterion=row["success_criterion"]
    prefix=""
    if row.get("related_group_id") is not None:
        previous=row.get("previous_group_decision")
        if previous:
            prefix=("Previous goal approved. " if previous=="APPROVED"
                    else "Previous goal declined. ")
        prefix+=f"Goal {row['related_position']} of {row['related_count']}. "
    if criterion is None and (row.get("suggestion_origin_response_id") is not None
                              or row.get("cognitive_reflection_id") is not None):
        ordinary=row.get("cognitive_offer_prefix")
        return ((ordinary+"\n\n" if ordinary is not None else "")
                +f"Suggested goal: {outcome}. Nothing is active yet. "
                "If you'd like to pursue it, tell me how to measure success, "
                f"starting with 'For this goal, success means ...'. Or reply '{REJECT}'.")
    if criterion is None:
        return (prefix+f"Draft goal: {outcome}. This goal is not active yet. "
                "Tell me how to measure success, starting with 'For this goal, success means ...'."
                if prefix else f"Draft goal: {outcome}. Nothing is active yet. "
                "Tell me how to measure success, starting with 'For this goal, success means ...'.")
    return (prefix+f"Proposed goal: {outcome}. Success: {criterion}. "
            f"No end date is set. Reply '{APPROVE}' to activate it or '{REJECT}' to decline.")


def _publish_transition(cur,actor,row,turn_id,event_type,correlation_id):
    from .goal_state import _publish
    return _publish(cur,actor,row["instance_id"],event_type,{
        "goal_id":str(row["goal_id"]),"candidate_version":row["version"],
        "source_turn_id":str(row["source_turn_id"]),
        "proposal_turn_id":str(row["proposal_turn_id"]),
        "decision_turn_id":str(turn_id),
    },correlation_id)


def _transition(cur,actor,row,turn_id,event_id,status):
    event=_publish_transition(cur,actor,row,turn_id,
        "goal.conversation_candidate."+status.lower()+".v1",event_id)
    cur.execute(
        """UPDATE goal_conversation_candidates
           SET status=%s,decision_turn_id=%s,decision_event_id=%s
           WHERE goal_id=%s AND version=%s AND user_id=%s AND instance_id=%s
             AND status='PENDING' RETURNING goal_id""",
        (status,turn_id,event,row["goal_id"],row["version"],actor.user_id,row["instance_id"]),
    )
    if cur.fetchone() is None:
        raise VersionConflict("goal candidate changed")


def supersede_on_ingress(cur,actor,*,instance_id,conversation_id,turn_id,
                         sequence,generation,text,event_id):
    """Only the immediately following explicit decision/refinement may continue.

    A topic change, vague yes, generic desire, new request or intervening input
    retires the old challenge; no stale approval can be recovered by guessing.
    """
    action=parse_goal_dialogue(text)
    continuation=action is not None and action.kind in (
        "APPROVE","REJECT","REFINE","CRITERION",
    )
    cur.execute(
        """SELECT * FROM goal_conversation_candidates
           WHERE user_id=%s AND instance_id=%s AND conversation_id=%s AND status='PENDING'
             AND (NOT %s OR proposal_sequence<>%s OR selection_generation<>%s)
           FOR UPDATE""",
        (actor.user_id,instance_id,conversation_id,continuation,sequence-1,generation),
    )
    for row in cur.fetchall():
        _transition(cur,actor,row,turn_id,event_id,"SUPERSEDED")


def _adjacent(cur,actor,*,instance_id,conversation_id,turn_id,generation):
    """Only a currently deliverable, exactly rendered prior proposal qualifies."""
    cur.execute(
        """SELECT p.*,t.input_text AS current_text,t.source_input_event_id AS current_event_id,
                  r.response_text AS delivered_text,origin.created_at AS original_at,
                  t.created_at AS approval_at,
                  jsonb_array_length(g.drafts) AS related_count,
                  g.source_turn_id AS group_source_turn_id
           FROM goal_conversation_candidates p
           LEFT JOIN goal_conversation_groups g
             ON g.group_id=p.related_group_id AND g.user_id=p.user_id AND g.instance_id=p.instance_id
             AND g.conversation_id=p.conversation_id AND g.selection_generation=p.selection_generation
           LEFT JOIN conversation_turns group_origin
             ON group_origin.turn_id=g.source_turn_id AND group_origin.conversation_id=g.conversation_id
             AND group_origin.user_id=g.user_id AND group_origin.instance_id=g.instance_id
           JOIN conversation_turns t ON t.turn_id=%s
             AND t.conversation_id=p.conversation_id AND t.user_id=p.user_id
             AND t.instance_id=p.instance_id AND t.sequence=p.proposal_sequence+1
           JOIN conversations conv ON conv.conversation_id=p.conversation_id
             AND conv.user_id=p.user_id AND conv.instance_id=p.instance_id
             AND conv.last_input_turn_id=t.turn_id
           JOIN conversation_turns origin ON origin.turn_id=p.source_turn_id
             AND origin.conversation_id=p.conversation_id AND origin.user_id=p.user_id
             AND origin.instance_id=p.instance_id
           JOIN conversation_responses r ON r.response_id=p.proposal_response_id
             AND r.turn_id=p.proposal_turn_id AND r.conversation_id=p.conversation_id
             AND r.user_id=p.user_id AND r.instance_id=p.instance_id
           WHERE p.user_id=%s AND p.instance_id=%s AND p.conversation_id=%s
             AND p.status='PENDING' AND p.selection_generation=%s
             AND t.selection_generation=p.selection_generation AND t.status='PENDING'
             AND r.selection_generation=p.selection_generation AND r.delivery_status='DELIVERED'
             AND r.delivered_at<=t.created_at AND origin.created_at<t.created_at
             AND t.created_at<=origin.created_at+interval '1 day'
             AND clock_timestamp()<=origin.created_at+interval '1 day'
             AND (p.related_group_id IS NULL OR (
                 g.group_id IS NOT NULL AND p.related_position<=jsonb_array_length(g.drafts)
                 AND t.created_at<=group_origin.created_at+interval '1 day'
                 AND clock_timestamp()<=group_origin.created_at+interval '1 day'))
             AND NOT EXISTS (
                 SELECT 1 FROM conversation_assistant_followups f
                 WHERE f.user_id=p.user_id AND f.instance_id=p.instance_id
                   AND f.conversation_id=p.conversation_id
                   AND f.delivered_at>r.delivered_at AND f.delivered_at<=t.created_at
             )
           FOR UPDATE OF p""",
        (turn_id,actor.user_id,instance_id,conversation_id,generation),
    )
    row=cur.fetchone()
    if (row is None or row["delivered_text"]!=render_candidate(row)
        or not _candidate_sources_current(cur,row,approval_turn_id=turn_id)):
        return None
    return row


def _candidate_sources_current(cur,row,*,approval_turn_id=None):
    """The criterion/proposal turn and original group request are evidence too."""
    uid,iid,cid=row["user_id"],row["instance_id"],row["conversation_id"]
    turns={row["source_turn_id"],row["proposal_turn_id"]}
    if approval_turn_id is not None:
        turns.add(approval_turn_id)
    if row.get("related_group_id") is not None:
        if row.get("group_source_turn_id") is None:
            return False
        turns.add(row["group_source_turn_id"])
    if not all(source_current(cur,uid,iid,cid,turn_id) for turn_id in turns):
        return False
    if row.get("contextual_signal_id") is not None:
        from .goal_contextual_capture import current_contextual_origin
        return current_contextual_origin(cur,row) is not None
    if row.get("suggestion_origin_response_id") is not None:
        return suggestion_origin_current(cur,row,allow_generated=(
            row["version"]==1 and approval_turn_id==row["source_turn_id"]
            and row["proposal_turn_id"]==row["source_turn_id"]))
    if row.get("cognitive_reflection_id") is not None:
        from .cognitive_goal_discovery import current_cognitive_origin
        return current_cognitive_origin(cur,row) is not None
    return True


def approved_conversation_origin_current(cur,user_id,instance_id,goal_id,
                                         source_turn_id,approval_turn_id):
    """Additional origin pins for an approved conversational Goal.
    Typed Goals without candidate history continue using their existing source
    contract. Never treat a related group as inherited authority.
    """
    cur.execute(
        """SELECT p.*,g.source_turn_id AS group_source_turn_id
           FROM goal_conversation_candidates p
           LEFT JOIN goal_conversation_groups g
             ON g.group_id=p.related_group_id AND g.user_id=p.user_id AND g.instance_id=p.instance_id
             AND g.conversation_id=p.conversation_id AND g.selection_generation=p.selection_generation
           WHERE p.goal_id=%s AND p.user_id=%s AND p.instance_id=%s
           ORDER BY p.version DESC LIMIT 1""",(goal_id,user_id,instance_id))
    row=cur.fetchone()
    if row is None:
        return True
    return (row["status"]=="APPROVED" and row["source_turn_id"]==source_turn_id
            and row["decision_turn_id"]==approval_turn_id
            and _candidate_sources_current(cur,row,approval_turn_id=approval_turn_id))


def _command_for(row,approval_turn_id):
    return CreateGoalCommand(
        instance_id=row["instance_id"],expected_generation=row["selection_generation"],
        idempotency_key=f"conversation-goal:{row['goal_id']}:{row['version']}",
        conversation_id=row["conversation_id"],evidence_turn_id=row["source_turn_id"],
        evidence_quote=row["source_quote"],approval_turn_id=approval_turn_id,
        goal_id=row["goal_id"],title=row["title"],desired_outcome=row["desired_outcome"],
        success_criterion=row["success_criterion"],horizon=row["horizon"],
    )


def validate_conversational_approval(cur,actor,command,source):
    """Alternative proof for the existing Goal owner command, never an API flag.

    The exact pending payload, generation, latest adjacent delivered challenge,
    authenticated approval wording and expiry are all required.
    """
    from .goal_contracts import ReviewStrategyEffectivenessCommand
    if isinstance(command,ReviewStrategyEffectivenessCommand):
        from .strategy_feedback_dialogue import validate_feedback_approval
        return validate_feedback_approval(cur,actor,command,source)
    if not isinstance(command,CreateGoalCommand) or command.parent_goal_id is not None:
        raise PermissionDenied("conversational approval only supports a root goal")
    if command.approval_turn_id is None or command.approval_turn_id==command.evidence_turn_id:
        raise PermissionDenied("a separate conversational approval is required")
    row=_adjacent(cur,actor,instance_id=command.instance_id,
        conversation_id=command.conversation_id,turn_id=command.approval_turn_id,
        generation=command.expected_generation)
    action=parse_goal_dialogue(row["current_text"]) if row else None
    if (row is None or row["success_criterion"] is None or action is None
            or action.kind!="APPROVE" or command!=_command_for(row,command.approval_turn_id)
            or source["input_text"]!=row["source_quote"]):
        raise PermissionDenied("goal approval does not match the delivered proposal")


def _retire_unusable(cur,actor,context,event_id):
    cur.execute(
        """SELECT * FROM goal_conversation_candidates
           WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
             AND status='PENDING' FOR UPDATE""",
        (actor.user_id,context.instance_id,context.conversation_id),
    )
    for row in cur.fetchall():
        _transition(cur,actor,row,context.turn_id,event_id,"SUPERSEDED")


def _group_fields(cur,actor,context,group_id):
    cur.execute(
        """SELECT g.*,t.input_text AS group_source_quote
           FROM goal_conversation_groups g JOIN conversation_turns t
             ON t.turn_id=g.source_turn_id AND t.conversation_id=g.conversation_id
             AND t.user_id=g.user_id AND t.instance_id=g.instance_id
           WHERE g.group_id=%s AND g.user_id=%s AND g.instance_id=%s
             AND g.conversation_id=%s AND g.selection_generation=%s""",
        (group_id,actor.user_id,context.instance_id,context.conversation_id,context.selection_generation))
    group=cur.fetchone()
    if group is None:
        raise VersionConflict("related Goal draft group outside current scope")
    drafts=tuple(GoalDraft.model_validate(d) for d in group["drafts"])
    if not 2<=len(drafts)<=MAX_RELATED_GOALS:
        raise VersionConflict("invalid related Goal draft group")
    return group,drafts


def _new_group(cur,actor,context,scoped,action):
    from .goal_state import _publish
    group_id=uuid5(NAMESPACE_URL,f"persona-agent/goal-candidate-group/{context.turn_id}")
    drafts=[d.model_dump(mode="json") for d in action.drafts]
    event=_publish(cur,actor,context.instance_id,"goal.conversation_group.proposed.v1",{
        "group_id":str(group_id),"source_turn_id":str(context.turn_id),
        "drafts":drafts,"authorizes_execution":False,
    },scoped["source_input_event_id"])
    cur.execute(
        """INSERT INTO goal_conversation_groups(group_id,user_id,instance_id,conversation_id,
             selection_generation,source_turn_id,drafts,created_event_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s)""",
        (group_id,actor.user_id,context.instance_id,context.conversation_id,
         context.selection_generation,context.turn_id,json.dumps(drafts),event))
    return _group_fields(cur,actor,context,group_id)


def _insert_candidate(cur,actor,context,scoped,response_id,*,goal_id,version,
                      outcome,criterion,source_turn,source_quote,group=None,
                      position=None,previous_decision=None,contextual=None,suggestion=None,
                      cognitive=None):
    from .goal_state import _publish
    group_id=group["group_id"] if group else None
    row={
        "goal_id":goal_id,"version":version,"user_id":actor.user_id,
        "instance_id":context.instance_id,"conversation_id":context.conversation_id,
        "selection_generation":context.selection_generation,
        "source_turn_id":source_turn,"source_quote":source_quote,"proposal_turn_id":context.turn_id,
        "desired_outcome":outcome,"success_criterion":criterion,
        "related_group_id":group_id,"related_position":position,
        "related_count":len(group["drafts"]) if group else None,
        "group_source_turn_id":group["source_turn_id"] if group else None,
        "previous_group_decision":previous_decision,
        "contextual_signal_id":contextual.signal_id if contextual else None,
        "contextual_reference_signal_id":contextual.reference_signal_id if contextual else None,
        "contextual_request_turn_id":contextual.request_turn_id if contextual else None,
        "suggestion_origin_response_id":suggestion["suggestion_origin_response_id"] if suggestion else None,
        "suggestion_signal_id":suggestion["suggestion_signal_id"] if suggestion else None,
        "suggestion_confidence":suggestion["suggestion_confidence"] if suggestion else None,
        "cognitive_reflection_id":cognitive["cognitive_reflection_id"] if cognitive else None,
        "cognitive_request_turn_id":cognitive["cognitive_request_turn_id"] if cognitive else None,
        "cognitive_source_digest":cognitive["cognitive_source_digest"] if cognitive else None,
        "cognitive_offer_prefix":cognitive.get("cognitive_offer_prefix") if cognitive else None,
    }
    publisher=actor
    if (suggestion is not None or cognitive is not None) and version==1:
        from .lifecycle import TrustedPlatformActor
        publisher=TrustedPlatformActor(user_id=actor.user_id,source_id=(
            "goal.cognitive_discovery.v1" if cognitive is not None else "goal.conversation_suggestion.v1"))
    created=_publish(cur,publisher,context.instance_id,"goal.conversation_candidate.proposed.v1",{
        "goal_id":str(goal_id),"candidate_version":version,
        "source_turn_id":str(source_turn),"proposal_turn_id":str(context.turn_id),
        "proposal_response_id":str(response_id),"has_success_criterion":criterion is not None,
        **({"related_group_id":str(group_id),"related_position":position} if group else {}),
        **({"contextual_signal_id":str(contextual.signal_id),
            "contextual_reference_signal_id":str(contextual.reference_signal_id),
            "contextual_request_turn_id":str(contextual.request_turn_id)} if contextual else {}),
        **({"suggestion_origin_response_id":str(row["suggestion_origin_response_id"]),
            "suggestion_signal_id":str(row["suggestion_signal_id"]),
            "suggestion_confidence":float(row["suggestion_confidence"]),
            "origin_kind":"PERSONA_SUGGESTED",
            "authorizes_execution":False} if suggestion else {}),
        **({"cognitive_reflection_id":str(row["cognitive_reflection_id"]),
            "cognitive_request_turn_id":str(row["cognitive_request_turn_id"]),
            "cognitive_source_digest":row["cognitive_source_digest"],
            "origin_kind":("COGNITIVE_PROACTIVE" if row["cognitive_offer_prefix"] is not None
                           else "COGNITIVE_DISCOVERY"),
            "authorizes_execution":False} if cognitive else {}),
    },scoped["source_input_event_id"])
    cur.execute(
        """INSERT INTO goal_conversation_candidates(
               goal_id,version,user_id,instance_id,conversation_id,selection_generation,
               source_turn_id,source_quote,proposal_turn_id,proposal_response_id,proposal_sequence,
               title,desired_outcome,success_criterion,horizon,created_event_id,
               related_group_id,related_position,previous_group_decision,
               contextual_signal_id,contextual_reference_signal_id,contextual_request_turn_id,
               suggestion_origin_response_id,suggestion_signal_id,suggestion_confidence,
               cognitive_reflection_id,cognitive_request_turn_id,cognitive_source_digest,cognitive_offer_prefix
           ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'OPEN',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (goal_id,version,actor.user_id,context.instance_id,context.conversation_id,
         context.selection_generation,source_turn,source_quote,context.turn_id,response_id,
         scoped["sequence"],outcome,outcome,criterion,created,group_id,position,previous_decision,
         row["contextual_signal_id"],row["contextual_reference_signal_id"],
         row["contextual_request_turn_id"],row["suggestion_origin_response_id"],
         row["suggestion_signal_id"],row["suggestion_confidence"],
         row["cognitive_reflection_id"],row["cognitive_request_turn_id"],row["cognitive_source_digest"],
         row["cognitive_offer_prefix"]))
    return row


def _group_candidate(cur,actor,context,scoped,response_id,group,drafts,position,previous=None):
    draft=drafts[position-1]
    return _insert_candidate(cur,actor,context,scoped,response_id,
        goal_id=uuid5(NAMESPACE_URL,f"persona-agent/goal-candidate/{group['group_id']}/{position}"),
        version=1,outcome=draft.outcome,criterion=draft.criterion,
        source_turn=group["source_turn_id"],source_quote=group["group_source_quote"],
        group=group,position=position,previous_decision=previous)


def _finish_with_source_fence(cur,actor,context,text,*,prior=None,new=None):
    # The Goal journal/candidate writes precede the Memory shared fence.
    # Withdrawn original, criterion, group or decision evidence rolls back
    # the whole response and every owner write, not just its display.
    lock_scope(cur,actor.user_id,context.instance_id)
    for row in (prior,new):
        if row is not None and not _candidate_sources_current(cur,row,approval_turn_id=context.turn_id):
            raise VersionConflict("Goal dialogue evidence changed before commit")
    return text


def _suggestion_source_signal(cur,uid,iid,cid,turn_id,generation,outcome,quote):
    """A rule-inferred, authenticated current objective, not model authority."""
    from .goal_suggestion_contracts import suggestion_outcome
    cur.execute(
        """SELECT s.signal_id,s.label,t.input_text
           FROM current_dialogue_intents s
           JOIN conversation_turns t ON t.turn_id=s.turn_id
             AND t.user_id=s.user_id AND t.instance_id=s.instance_id
             AND t.conversation_id=s.conversation_id
             AND t.source_input_event_id=s.source_event_id
             AND t.sequence=s.turn_sequence
           JOIN events e ON e.event_id=s.source_event_id AND e.user_id=s.user_id
             AND e.instance_id=s.instance_id
           WHERE s.user_id=%s AND s.instance_id=%s AND s.conversation_id=%s
             AND s.turn_id=%s AND t.selection_generation=%s
             AND s.intent_kind='OBJECTIVE' AND s.epistemic_status='RULE_INFERRED'
             AND s.proposal_status='UNREVIEWED' AND s.related_signal_id IS NULL
             AND s.confidence>=0.85
             AND e.event_type='conversation.user_text.received.v1'
             AND e.trust_level='AUTHENTICATED_USER' AND e.payload->>'turn_id'=%s""",
        (uid,iid,cid,turn_id,generation,str(turn_id)))
    signal=cur.fetchone()
    if (signal is None or signal["input_text"]!=quote or signal["label"]!=outcome
        or suggestion_outcome(quote)!=outcome):
        return None
    return signal["signal_id"]


def suggestion_origin_current(cur,row,*,allow_generated=False):
    """Retain the original platform offer through criterion-only revisions."""
    uid,iid,cid=row["user_id"],row["instance_id"],row["conversation_id"]
    signal=_suggestion_source_signal(cur,uid,iid,cid,row["source_turn_id"],
        row["selection_generation"],row["desired_outcome"],row["source_quote"])
    if (signal is None or signal!=row["suggestion_signal_id"]
        or row["suggestion_confidence"] is None or float(row["suggestion_confidence"])<0.85):
        return False
    if allow_generated:
        # Only the initial response transaction may precede delivery.
        return True
    cur.execute(
        """SELECT p.*,r.response_text AS original_text,
                  response_lineage_current(r.response_id,r.user_id,r.instance_id) AS response_current
           FROM goal_conversation_candidates p
           JOIN conversation_responses r ON r.response_id=p.proposal_response_id
             AND r.user_id=p.user_id AND r.instance_id=p.instance_id
             AND r.conversation_id=p.conversation_id AND r.turn_id=p.proposal_turn_id
             AND r.selection_generation=p.selection_generation
           WHERE p.goal_id=%s AND p.version=1 AND p.user_id=%s AND p.instance_id=%s
             AND p.conversation_id=%s AND p.suggestion_origin_response_id=%s
             AND p.proposal_response_id=p.suggestion_origin_response_id
             AND p.source_turn_id=p.proposal_turn_id AND r.delivery_status='DELIVERED'""",
        (row["goal_id"],uid,iid,cid,row["suggestion_origin_response_id"]))
    original=cur.fetchone()
    return (original is not None and original["response_current"]
            and original["source_turn_id"]==row["source_turn_id"]
            and original["source_quote"]==row["source_quote"]
            and original["desired_outcome"]==row["desired_outcome"]
            and original["selection_generation"]==row["selection_generation"]
            and original["suggestion_signal_id"]==signal
            and original["suggestion_confidence"]==row["suggestion_confidence"]
            and original["original_text"]==render_candidate(original))


def admit_persona_suggestion(cur,actor,context,scoped,response_id,candidate):
    """Offer one inert candidate on the clean foreground response path."""
    from .goal_suggestion_contracts import validate_suggestion
    text=scoped["input_text"]
    outcome=validate_suggestion(text,candidate)
    if outcome is None or scoped["sequence"]!=1:
        return None
    uid,iid,cid=actor.user_id,context.instance_id,context.conversation_id
    signal=_suggestion_source_signal(cur,uid,iid,cid,context.turn_id,
        context.selection_generation,outcome,text)
    if signal is None:
        return None
    # Advisory exact-outcome suppression, not global execution serialization.
    cur.execute(
        """SELECT 1 FROM goal_records
           WHERE user_id=%s AND instance_id=%s AND status<>'ABANDONED'
             AND lower(btrim(desired_outcome))=lower(%s)
           UNION ALL
           SELECT 1 FROM goal_conversation_candidates
           WHERE user_id=%s AND instance_id=%s AND (
                 (conversation_id=%s AND status='PENDING')
                 OR (version=1 AND suggestion_origin_response_id IS NOT NULL
                     AND created_at>=clock_timestamp()-interval '7 days'
                     AND lower(btrim(desired_outcome))=lower(%s)))
           LIMIT 1""",(uid,iid,outcome,uid,iid,cid,outcome))
    if cur.fetchone() is not None:
        return None
    row=_insert_candidate(cur,actor,context,scoped,response_id,
        goal_id=uuid5(NAMESPACE_URL,f"persona-agent/goal-candidate/{context.turn_id}"),
        version=1,outcome=outcome,criterion=None,source_turn=context.turn_id,source_quote=text,
        suggestion={"suggestion_origin_response_id":response_id,"suggestion_signal_id":signal,
                    "suggestion_confidence":candidate.confidence})
    return _finish_with_source_fence(cur,actor,context,render_candidate(row),new=row)


def _admit_cognitive_discovery(cur,actor,context,scoped,response_id,generated,*,reply_prefix=None):
    """The model proposes a new outcome, never the source or a commitment.

    Invited discovery returns a canonical abstention. Proactive admission
    instead returns None on any decline and leaves ordinary reply unchanged.
    """
    from .cognitive_goal_contracts import qualified_draft,origin_digest
    from .cognitive_goal_discovery import read_discovery_source
    from .memory_read_policy import require_historical_read_fence
    source=context.cognitive_goal_source
    proactive=reply_prefix is not None
    if (source is None or source.proactive!=proactive or context.cognitive_goal_fence is None
            or generated is None):
        return None if proactive else "I don't have a sufficiently clear recent observation to suggest a new goal."
    if proactive:
        # Preserve a short natural reply, never add a second question or an
        # approval-like prompt to it. Exact complete challenge is persisted.
        from .cognitive_goal_contracts import CognitiveGoalDraft
        if (not 1<=len(reply_prefix)<=600 or "?" in reply_prefix
                or APPROVE.casefold() in reply_prefix.casefold()
                or REJECT.casefold() in reply_prefix.casefold()
                or type(generated.cognitive_goal_draft) is not CognitiveGoalDraft):
            return None
        raw=generated.cognitive_goal_draft.model_dump_json()
    else:
        raw=generated.text
    outcome=qualified_draft(raw,source)
    if outcome is None:
        return None if proactive else "I don't have a sufficiently grounded new goal to suggest from that discussion."
    uid,iid,cid=actor.user_id,context.instance_id,context.conversation_id
    current=read_discovery_source(cur,uid,iid,cid,context.selection_generation,context.turn_id,
                                  new_request=True,proactive=proactive)
    if current!=source:
        return None if proactive else "I don't have a current observation that supports that suggestion."
    cur.execute(
        """SELECT 1 FROM goal_records WHERE user_id=%s AND instance_id=%s
             AND status<>'ABANDONED' AND lower(btrim(desired_outcome))=lower(%s)
           UNION ALL
           SELECT 1 FROM goal_conversation_candidates
             WHERE user_id=%s AND instance_id=%s AND version=1
               AND cognitive_reflection_id=%s
               AND lower(btrim(desired_outcome))=lower(%s)
               AND created_at>=clock_timestamp()-interval '7 days'
           LIMIT 1""",(uid,iid,outcome,uid,iid,source.reflection_id,outcome))
    if cur.fetchone() is not None:
        return None if proactive else "That outcome already has a goal or a recent suggestion. I won't duplicate it."
    row=_insert_candidate(cur,actor,context,scoped,response_id,
        goal_id=uuid5(NAMESPACE_URL,f"persona-agent/goal-candidate/{context.turn_id}"),
        version=1,outcome=outcome,criterion=None,source_turn=source.source_turn_id,
        source_quote=source.source_quote,cognitive={
            "cognitive_reflection_id":source.reflection_id,
            "cognitive_request_turn_id":source.request_turn_id,
            "cognitive_source_digest":origin_digest(source,outcome),
            "cognitive_offer_prefix":reply_prefix,
        })
    text=_finish_with_source_fence(cur,actor,context,render_candidate(row),new=row)
    # Revalidate the snapshot observed BEFORE inference after normal owner
    # writes and the late Memory fence. Do not silently substitute a new fence.
    require_historical_read_fence(cur,uid,iid,context.cognitive_goal_fence)
    return text


def admit_proactive_cognitive_suggestion(cur,actor,context,scoped,response_id,generated,reply):
    """Optional addition to an otherwise eligible primary response."""
    return _admit_cognitive_discovery(cur,actor,context,scoped,response_id,generated,
                                      reply_prefix=reply)


def apply_goal_dialogue(cur,actor,context,scoped,response_id,action,*,generated=None):
    """Return canonical text; all mutations commit with the response.

    One adjacent delivered challenge at a time, including related drafts.
    A group only advances after an explicit individual approval or rejection.
    """
    from .goal_state import _create_goal_from_conversation
    event_id=scoped["source_input_event_id"]
    prior=None
    group=None
    drafts=()
    if action.kind=="COGNITIVE_PROPOSE":
        _retire_unusable(cur,actor,context,event_id)
        return _admit_cognitive_discovery(cur,actor,context,scoped,response_id,generated)
    if action.kind=="CONTEXTUAL_PROPOSE":
        from .goal_contextual_capture import resolve_contextual_goal
        _retire_unusable(cur,actor,context,event_id)
        origin=resolve_contextual_goal(
            cur,actor.user_id,context.instance_id,context.conversation_id,
            context.selection_generation,context.turn_id,new_request=True)
        if origin is None:
            return ("I'm not sure which outcome you want to make a goal. "
                    "Please restate the intended goal in your own words.")
        row=_insert_candidate(cur,actor,context,scoped,response_id,
            goal_id=uuid5(NAMESPACE_URL,f"persona-agent/goal-candidate/{context.turn_id}"),
            version=1,outcome=origin.outcome,criterion=None,
            source_turn=origin.source_turn_id,source_quote=origin.source_quote,
            contextual=origin)
        return _finish_with_source_fence(cur,actor,context,render_candidate(row),new=row)
    if action.kind not in ("PROPOSE","PROPOSE_GROUP"):
        prior=_adjacent(cur,actor,instance_id=context.instance_id,
            conversation_id=context.conversation_id,turn_id=context.turn_id,
            generation=context.selection_generation)
        if prior is None:
            _retire_unusable(cur,actor,context,event_id)
            return NO_PENDING
        if prior["related_group_id"] is not None:
            group,drafts=_group_fields(cur,actor,context,prior["related_group_id"])
    if action.kind in ("APPROVE","REJECT"):
        if action.kind=="APPROVE":
            if prior["success_criterion"] is None:
                _transition(cur,actor,prior,context.turn_id,event_id,"SUPERSEDED")
                return "The goal needs a success criterion before approval. Please state the goal and how to measure success."
            command=_command_for(prior,context.turn_id)
            result=_create_goal_from_conversation(cur,actor,command)
            _transition(cur,actor,prior,context.turn_id,result.event_id,"APPROVED")
            status="APPROVED"
            message=f"Goal approved: {prior['desired_outcome']}. It is now active; no task has been completed."
        else:
            _transition(cur,actor,prior,context.turn_id,event_id,"REJECTED")
            status="REJECTED"
            message="I won't activate that goal."
        next_row=None
        if group is not None and prior["related_position"]<len(drafts):
            next_row=_group_candidate(cur,actor,context,scoped,response_id,group,drafts,
                                     prior["related_position"]+1,status)
            message=render_candidate(next_row)
        return _finish_with_source_fence(cur,actor,context,message,prior=prior,new=next_row)
    if prior and prior["version"]>=MAX_REVISIONS:
        _transition(cur,actor,prior,context.turn_id,event_id,"SUPERSEDED")
        return "Please restate the complete goal and its success criterion as a new proposal."
    if prior:
        _transition(cur,actor,prior,context.turn_id,event_id,"SUPERSEDED")
    else:
        _retire_unusable(cur,actor,context,event_id)
    if action.kind=="PROPOSE_GROUP":
        group,drafts=_new_group(cur,actor,context,scoped,action)
        row=_group_candidate(cur,actor,context,scoped,response_id,group,drafts,1)
    else:
        outcome=prior["desired_outcome"] if action.kind=="CRITERION" else action.outcome
        criterion=action.criterion
        source_turn=prior["source_turn_id"] if action.kind=="CRITERION" else context.turn_id
        source_quote=prior["source_quote"] if action.kind=="CRITERION" else scoped["input_text"]
        goal_id=prior["goal_id"] if prior else uuid5(NAMESPACE_URL,f"persona-agent/goal-candidate/{context.turn_id}")
        version=prior["version"]+1 if prior else 1
        contextual=None
        if prior and action.kind=="CRITERION" and prior["contextual_signal_id"] is not None:
            from .goal_contextual_capture import current_contextual_origin
            contextual=current_contextual_origin(cur,prior)
            if contextual is None:
                raise VersionConflict("contextual Goal source changed")
        suggestion=None
        if prior and action.kind=="CRITERION" and prior["suggestion_origin_response_id"] is not None:
            suggestion={name:prior[name] for name in (
                "suggestion_origin_response_id","suggestion_signal_id","suggestion_confidence")}
        cognitive=None
        if prior and action.kind=="CRITERION" and prior["cognitive_reflection_id"] is not None:
            cognitive={name:prior[name] for name in (
                "cognitive_reflection_id","cognitive_request_turn_id","cognitive_source_digest",
                "cognitive_offer_prefix")}
        row=_insert_candidate(cur,actor,context,scoped,response_id,
            goal_id=goal_id,version=version,outcome=outcome,criterion=criterion,
            source_turn=source_turn,source_quote=source_quote,group=group,
            position=prior["related_position"] if prior else None,contextual=contextual,
            suggestion=suggestion,cognitive=cognitive)
    return _finish_with_source_fence(cur,actor,context,render_candidate(row),prior=prior,new=row)


def list_goal_candidates(connection,actor,instance_id,*,limit=60):
    """Read scoped proposal revisions without reactivating stale challenges."""
    from psycopg.rows import dict_row
    from .conversation import _require_actor
    from .goal_state import _read_selected
    from .operation_contracts import require_idle
    from .goal_conversation_contracts import GoalCandidateView
    require_idle(connection)
    _require_actor(actor)
    if not 1<=limit<=120:
        raise ValueError("invalid candidate list limit")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _read_selected(cur,actor,instance_id)
            cur.execute(
                """SELECT p.goal_id,p.version,p.conversation_id,p.selection_generation,
                          p.source_turn_id,p.proposal_turn_id,p.proposal_response_id,
                          p.desired_outcome,p.success_criterion,p.horizon,p.status,p.decision_turn_id,
                          p.related_group_id,p.related_position,jsonb_array_length(g.drafts) AS related_count,
                          p.contextual_signal_id,p.contextual_reference_signal_id,p.contextual_request_turn_id,
                          p.suggestion_origin_response_id,p.suggestion_signal_id,p.suggestion_confidence,
                          p.cognitive_reflection_id,p.cognitive_request_turn_id,p.cognitive_source_digest,
                          p.cognitive_offer_prefix,(p.cognitive_offer_prefix IS NOT NULL) AS cognitive_proactive,
                          p.user_id,p.instance_id,p.source_quote,
                          (p.status='PENDING' AND p.success_criterion IS NOT NULL
                           AND workflow_source_current(p.user_id,p.instance_id,p.conversation_id,
                               p.source_turn_id,p.proposal_turn_id)
                           AND (p.related_group_id IS NULL OR (
                               g.group_id IS NOT NULL
                               AND p.related_position<=jsonb_array_length(g.drafts)
                               AND clock_timestamp()<=group_origin.created_at+interval '1 day'
                               AND workflow_source_current(p.user_id,p.instance_id,p.conversation_id,
                                   g.source_turn_id,NULL)))
                           AND s.mode='FOREGROUND' AND s.generation=p.selection_generation
                           AND c.last_input_turn_id=p.proposal_turn_id
                           AND r.delivery_status='DELIVERED'
                           AND clock_timestamp()<=origin.created_at+interval '1 day'
                           AND NOT EXISTS (
                               SELECT 1 FROM conversation_assistant_followups f
                               WHERE f.user_id=p.user_id AND f.instance_id=p.instance_id
                                 AND f.conversation_id=p.conversation_id
                                 AND f.delivered_at>r.delivered_at
                           )) AS approval_available
                   FROM goal_conversation_candidates p
                   LEFT JOIN goal_conversation_groups g
                     ON g.group_id=p.related_group_id AND g.user_id=p.user_id AND g.instance_id=p.instance_id
                     AND g.conversation_id=p.conversation_id AND g.selection_generation=p.selection_generation
                   LEFT JOIN conversation_turns group_origin
                     ON group_origin.turn_id=g.source_turn_id AND group_origin.conversation_id=g.conversation_id
                     AND group_origin.user_id=g.user_id AND group_origin.instance_id=g.instance_id
                   JOIN persona_selection s ON s.user_id=p.user_id AND s.instance_id=p.instance_id
                   JOIN conversations c ON c.conversation_id=p.conversation_id
                       AND c.user_id=p.user_id AND c.instance_id=p.instance_id
                   JOIN conversation_turns origin ON origin.turn_id=p.source_turn_id
                       AND origin.conversation_id=p.conversation_id AND origin.user_id=p.user_id
                       AND origin.instance_id=p.instance_id
                   JOIN conversation_responses r ON r.response_id=p.proposal_response_id
                       AND r.user_id=p.user_id AND r.instance_id=p.instance_id
                   WHERE p.user_id=%s AND p.instance_id=%s
                   ORDER BY p.created_at DESC,p.goal_id,p.version DESC LIMIT %s""",
                (actor.user_id,instance_id,limit),
            )
            from .goal_contextual_capture import current_contextual_origin
            result=[]
            for row in cur.fetchall():
                if row["approval_available"] and row["contextual_signal_id"] is not None:
                    row["approval_available"]=current_contextual_origin(cur,row) is not None
                if row["approval_available"] and row["suggestion_origin_response_id"] is not None:
                    row["approval_available"]=suggestion_origin_current(cur,row)
                if row["approval_available"] and row["cognitive_reflection_id"] is not None:
                    from .cognitive_goal_discovery import current_cognitive_origin
                    row["approval_available"]=current_cognitive_origin(cur,row) is not None
                for field in ("user_id","instance_id","source_quote","cognitive_source_digest",
                              "cognitive_offer_prefix"):
                    row.pop(field)
                result.append(GoalCandidateView.model_validate(row))
            return tuple(result)
