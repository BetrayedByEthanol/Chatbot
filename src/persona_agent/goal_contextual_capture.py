"""Read current Conversation-owned objective signals for explicit Goal drafting.

A model may recognize an objective in ordinary discussion, but cannot create
a Goal, invent a metric, resolve an ambiguous reference or approve a draft.
Only an authenticated later request to make the discussed objective a goal
can enter the existing Goal-owned candidate lifecycle.
"""
from dataclasses import dataclass
from datetime import timedelta
import re
from uuid import UUID

from .goal_conversation_contracts import parse_goal_dialogue
from .intent_interpretation import (
    classify_intent,conservative_implicit_objective,should_interpret_with_model,
)
# Keep the pure contextual_outcome contract importable without Psycopg.
# Database/runtime dependencies are imported only by the owner read paths.


OBJECTIVE_WINDOW=3
_NEEDS_RESTATEMENT=re.compile(
    r"\b(?:maybe|perhaps|hypothetically|suppose|imagine|if|unless|but|or|and|then|also|"
    r"not|never|don't|doesn't|can't|cannot|wouldn't|shouldn't|didn't)\b",re.I,
)
_MODEL_PREFACE=re.compile(
    r"^(?:lately\s+)?(?:i(?:'ve| have) been thinking about|"
    r"i(?:'m| am) thinking about|i(?:'ve| have) been considering)\s+",re.I,
)


@dataclass(frozen=True)
class ContextualGoalOrigin:
    signal_id:UUID
    reference_signal_id:UUID
    request_turn_id:UUID
    source_turn_id:UUID
    source_quote:str
    outcome:str
    source_ids:tuple[UUID,...]
    broad_dependency:bool


def contextual_outcome(text,label,epistemic_status):
    """Quote-grounded outcome only; no generated success criterion.

    Preserve the objective phrase already observed by Conversation. For a
    model cue, use the whole single-clause source (minus a recognized
    discussion preface), not a selectively quoted fragment of a condition.
    Unclear, compound or negated sources require explicit restatement.
    """
    if not isinstance(text,str) or not 1<=len(text)<=300:
        return None
    if parse_goal_dialogue(text) is not None:
        return None
    value=text.strip()
    if (not value or any(c in value for c in ('\r','\n','\t','?',';',':','"'))
        or _NEEDS_RESTATEMENT.search(value.replace("’","'"))):
        return None
    body=value.rstrip(".!").strip()
    if "." in body or "!" in body or "," in body:
        return None
    if epistemic_status=="RULE_INFERRED":
        draft=classify_intent(text) or conservative_implicit_objective(text)
        if draft is None or draft.kind!="OBJECTIVE" or draft.label!=label:
            return None
        outcome=label.strip().rstrip(".!").strip()
        outcome=_MODEL_PREFACE.sub("",outcome,count=1)
    elif epistemic_status=="MODEL_PROPOSED":
        if not should_interpret_with_model(text) or not label or label not in text:
            return None
        outcome=_MODEL_PREFACE.sub("",body,count=1)
    else:
        return None
    if not 3<=len(outcome)<=120 or outcome not in text:
        return None
    return outcome


def _current_signal(cur,uid,iid,cid,signal_id,generation,request_at):
    # The current view includes the model response's delivered lineage and
    # raw Memory dependencies, not just its untrusted classification label.
    cur.execute(
        """SELECT s.*,t.input_text,t.created_at AS source_at,t.sequence,
                  r.response_id AS delivered_response_id,r.delivered_at,
                  e.event_type,e.trust_level,e.payload
           FROM current_dialogue_intents s
           JOIN conversation_turns t ON t.turn_id=s.turn_id
             AND t.conversation_id=s.conversation_id AND t.user_id=s.user_id AND t.instance_id=s.instance_id
             AND t.source_input_event_id=s.source_event_id AND t.sequence=s.turn_sequence
           JOIN conversation_responses r ON r.turn_id=t.turn_id AND r.conversation_id=t.conversation_id
             AND r.user_id=t.user_id AND r.instance_id=t.instance_id
           JOIN events e ON e.event_id=s.source_event_id AND e.user_id=s.user_id AND e.instance_id=s.instance_id
           WHERE s.signal_id=%s AND s.user_id=%s AND s.instance_id=%s AND s.conversation_id=%s
             AND t.selection_generation=%s AND r.selection_generation=t.selection_generation
             AND r.delivery_status='DELIVERED' AND r.delivered_at<=%s AND t.created_at<%s
             AND (s.source_response_id IS NULL OR s.source_response_id=r.response_id)""",
        (signal_id,uid,iid,cid,generation,request_at,request_at))
    row=cur.fetchone()
    if (row is None or row["event_type"]!="conversation.user_text.received.v1"
        or row["trust_level"]!="AUTHENTICATED_USER"
        or row["payload"].get("turn_id")!=str(row["turn_id"])
        or row["confidence"]<0.75 or row["proposal_status"]!="UNREVIEWED"
        or row["turn_id"] not in row["source_ids"]):
        return None
    return row


def resolve_contextual_goal(cur,uid,iid,cid,generation,request_turn_id,*,new_request=False):
    """Bounded unique recent objective + immediate delivered reference.

    Exactly one objective in the last three turns, either adjacent or
    connected by one adjacent REQUEST explicitly linked by Conversation.
    Never fall back to an older eligible objective after a newer candidate
    was corrected/withdrawn. No cross-session or fuzzy topic guesses.
    """
    from .workflow_evidence import source_current
    from .raw_context import MAX_RAW_SOURCES

    cur.execute(
        """SELECT t.turn_id,t.input_text,t.sequence,t.created_at,
                  clock_timestamp() AS now,e.event_type,e.trust_level,e.payload
           FROM conversation_turns t JOIN events e ON e.event_id=t.source_input_event_id
             AND e.user_id=t.user_id AND e.instance_id=t.instance_id
           WHERE t.turn_id=%s AND t.user_id=%s AND t.instance_id=%s AND t.conversation_id=%s
             AND t.selection_generation=%s""",
        (request_turn_id,uid,iid,cid,generation))
    request=cur.fetchone()
    if (request is None or request["event_type"]!="conversation.user_text.received.v1"
        or request["trust_level"]!="AUTHENTICATED_USER"
        or request["payload"].get("turn_id")!=str(request_turn_id)):
        return None
    action=parse_goal_dialogue(request["input_text"])
    if action is None or action.kind!="CONTEXTUAL_PROPOSE":
        return None
    if not source_current(cur,uid,iid,cid,request_turn_id):
        return None
    sequence=request["sequence"]
    # Count raw objective identities first. Filtering invalid evidence out
    # before the ambiguity check could silently retarget "that".
    cur.execute(
        """SELECT signal_id,turn_sequence,intent_kind,related_signal_id
           FROM conversation_intent_signals
           WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
             AND turn_sequence>=%s AND turn_sequence<%s
           ORDER BY turn_sequence""",
        (uid,iid,cid,max(1,sequence-OBJECTIVE_WINDOW),sequence))
    signals=cur.fetchall()
    objectives=[s for s in signals if s["intent_kind"]=="OBJECTIVE"]
    if len(objectives)!=1:
        return None
    source=objectives[0]
    reference=next((s for s in signals if s["turn_sequence"]==sequence-1),None)
    if reference is None or source["related_signal_id"] is not None:
        return None
    if reference["signal_id"]!=source["signal_id"] and (
        source["turn_sequence"]!=sequence-2 or reference["intent_kind"]!="REQUEST"
        or reference["related_signal_id"]!=source["signal_id"]
    ):
        return None
    root=_current_signal(cur,uid,iid,cid,source["signal_id"],generation,request["created_at"])
    last=(root if reference["signal_id"]==source["signal_id"] else
          _current_signal(cur,uid,iid,cid,reference["signal_id"],generation,request["created_at"]))
    if root is None or last is None:
        return None
    expiry=root["source_at"]+timedelta(days=1)
    if request["created_at"]>expiry or (new_request and request["now"]>expiry):
        return None
    # An intervening assistant follow-up changes the actual discourse
    # referent; do not assume the previous user objective still dominates.
    cur.execute(
        """SELECT 1 FROM conversation_assistant_followups
           WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
             AND delivered_at>%s AND delivered_at<=%s LIMIT 1""",
        (uid,iid,cid,root["delivered_at"],request["created_at"]))
    if cur.fetchone() is not None:
        return None
    outcome=contextual_outcome(root["input_text"],root["label"],root["epistemic_status"])
    if outcome is None:
        return None
    ids=set(root["source_ids"])|set(last["source_ids"])|{request_turn_id}
    # Leave space for the candidate criterion/proposal and decision pins.
    if len(ids)>MAX_RAW_SOURCES-4:
        return None
    # Validate the entire bounded dependency set in one owner query, not
    # one round trip per source (which may multiply across revision checks).
    cur.execute("SELECT raw_context_sources_current(%s,%s,%s,%s::uuid[]) AS eligible",
                (uid,iid,cid,list(sorted(ids))))
    if not cur.fetchone()["eligible"]:
        return None
    return ContextualGoalOrigin(
        root["signal_id"],last["signal_id"],request_turn_id,root["turn_id"],
        root["input_text"],outcome,tuple(sorted(ids)),
        bool(root["broad_dependency"] or last["broad_dependency"]),
    )


def current_contextual_origin(cur,row):
    """Return exact still-current contextual provenance, or None.

    Revisions that merely clarify a criterion keep the original adoption
    request. An explicit replacement of the desired outcome instead uses
    the existing new authenticated source contract.
    """
    if row.get("contextual_signal_id") is None:
        return None
    origin=resolve_contextual_goal(
        cur,row["user_id"],row["instance_id"],row["conversation_id"],
        row["selection_generation"],row["contextual_request_turn_id"])
    if (origin is None or origin.signal_id!=row["contextual_signal_id"]
        or origin.reference_signal_id!=row["contextual_reference_signal_id"]
        or origin.source_turn_id!=row["source_turn_id"]
        or origin.source_quote!=row["source_quote"]
        or origin.outcome!=row["desired_outcome"]):
        return None
    return origin


def contextual_response_dependencies(cur,uid,iid,cid,turn_id,response_id):
    """Exact raw dependencies of contextual, persona-suggested or cognitive Goal replies.

    Used at the existing response commit/delivery boundary; generic
    unrelated responses and retirement messages carry no contextual text.
    """
    cur.execute(
        """SELECT * FROM goal_conversation_candidates
           WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
             AND (contextual_signal_id IS NOT NULL OR suggestion_origin_response_id IS NOT NULL
                  OR cognitive_reflection_id IS NOT NULL)
             AND (proposal_response_id=%s OR
                  (decision_turn_id=%s AND status='APPROVED'))""",
        (uid,iid,cid,response_id,turn_id))
    rows=cur.fetchall()
    if not rows:
        return None
    from .runtime import VersionConflict
    from .conversation_contracts import RawContextFence
    from .raw_context import MAX_RAW_SOURCES

    ids={turn_id}
    broad=False
    reusable=True
    for row in rows:
        if row["cognitive_reflection_id"] is not None:
            from .cognitive_goal_discovery import current_cognitive_origin
            source=current_cognitive_origin(cur,row)
            if source is None:
                raise VersionConflict("cognitive Goal discovery evidence changed before response")
            ids.update(source.source_ids)
            # Cognitive proposals retain a broad Memory revision fence. Do
            # not reuse their assistant text as ordinary raw dialogue input.
            broad=True
            reusable=False
        elif row["contextual_signal_id"] is not None:
            origin=current_contextual_origin(cur,row)
            if origin is None:
                raise VersionConflict("contextual Goal evidence changed before response")
            ids.update(origin.source_ids)
            broad=broad or origin.broad_dependency
        else:
            from .goal_conversation import suggestion_origin_current
            if not suggestion_origin_current(cur,row):
                raise VersionConflict("persona Goal suggestion evidence changed before response")
        ids.update((row["source_turn_id"],row["proposal_turn_id"]))
    if len(ids)>MAX_RAW_SOURCES:
        raise VersionConflict("contextual Goal response evidence exceeds bound")
    return RawContextFence(tuple(sorted(ids)),reusable=reusable),broad
