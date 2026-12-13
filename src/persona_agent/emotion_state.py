"""P2-07 Emotion domain: simulated affect, decay, uncertain user signals.

Authenticated source statements can contribute small, independently labelled
appraisals. They never prove a user's internal emotion and never mutate
stable persona traits, memories, goals or permissions.
"""

from dataclasses import dataclass
from datetime import datetime,timedelta,timezone
from math import exp,log
from decimal import Decimal,ROUND_HALF_UP
from uuid import UUID,uuid4
from typing import Literal

from psycopg import Connection
from psycopg.rows import dict_row

from .affect_events import write_domain_event
from .contracts import TrustedActor
from .conversation import _require_actor
from .operation_contracts import require_idle
from .runtime import PermissionDenied
from .affect_lineage import current_sources,projection_current,source_current
from .memory_read_policy import capture_historical_read_fence,require_historical_read_fence


EMOTION_CONSUMER="emotion.user_signal.v1"
_BASELINE=(0.0,0.25,0.5)
_HALF_LIFE_HOURS=8.0


@dataclass(frozen=True)
class AffectSignal:
    kind:str
    user_label:str|None
    confidence:float
    valence_delta:float
    arousal_delta:float
    engagement_delta:float


@dataclass(frozen=True)
class UserAffectCue:
    """A direct self-report, not independently verified affect."""
    label: str
    confidence_hint: float


@dataclass(frozen=True)
class PersonaReaction:
    """Turn-local expressive intent, not persistent persona mood."""
    label: Literal["WARMTH", "CONCERN", "ENTHUSIASM", "APPRECIATION", "REPAIR",
                   "POSITIVE_SURPRISE", "SUPPORTIVE_REAPPRAISAL"]


@dataclass(frozen=True)
class MoodContribution:
    valence: float
    arousal: float
    engagement: float


@dataclass(frozen=True)
class AppraisalDecision:
    signal: AffectSignal
    user_affect: UserAffectCue | None
    reaction: PersonaReaction
    mood: MoodContribution | None


@dataclass(frozen=True)
class EmotionSnapshot:
    user_id:UUID
    instance_id:UUID
    version:int
    valence:float
    arousal:float
    engagement:float
    baseline_valence:float
    baseline_arousal:float
    baseline_engagement:float
    last_source_at:datetime|None
    tentative_user_affect:str|None
    affect_confidence:float|None
    affect_expires_at:datetime|None


_SIGNALS={
    "i am happy":AffectSignal("USER_POSITIVE","HAPPY",0.82,0.20,0.02,0.04),
    "i'm happy":AffectSignal("USER_POSITIVE","HAPPY",0.82,0.20,0.02,0.04),
    "i feel happy":AffectSignal("USER_POSITIVE","HAPPY",0.82,0.20,0.02,0.04),
    "i am sad":AffectSignal("USER_NEGATIVE","SAD",0.82,-0.10,0.00,0.02),
    "i'm sad":AffectSignal("USER_NEGATIVE","SAD",0.82,-0.10,0.00,0.02),
    "i feel sad":AffectSignal("USER_NEGATIVE","SAD",0.82,-0.10,0.00,0.02),
    "i am excited":AffectSignal("USER_EXCITED","EXCITED",0.82,0.20,0.15,0.04),
    "i'm excited":AffectSignal("USER_EXCITED","EXCITED",0.82,0.20,0.15,0.04),
    "i am frustrated":AffectSignal("USER_FRUSTRATED","FRUSTRATED",0.82,-0.12,0.08,0.02),
    "i'm frustrated":AffectSignal("USER_FRUSTRATED","FRUSTRATED",0.82,-0.12,0.08,0.02),
    "thank you":AffectSignal("GRATITUDE",None,0.98,0.10,0.00,0.02),
    "thanks":AffectSignal("GRATITUDE",None,0.98,0.10,0.00,0.02),
    "that helped":AffectSignal("HELPFUL_FEEDBACK",None,0.98,0.08,0.00,0.00),
    "that was helpful":AffectSignal("HELPFUL_FEEDBACK",None,0.98,0.08,0.00,0.00),
    "that was not helpful":AffectSignal("UNHELPFUL_FEEDBACK",None,0.98,-0.08,0.00,0.00),
}


def affect_correction_label(text: str) -> str | None:
    """Exact present-tense self-negation; never infer the opposite feeling.

    A correction withdraws the usefulness of an older matching current
    estimate, not the historical fact that a report occurred.
    """
    if not 2 <= len(text) <= 120 or "\n" in text or "\r" in text:
        return None
    phrase = text.strip().replace("’", "'").casefold().rstrip("!.").strip()
    for prefix in ("actually, ", "no, "):
        if phrase.startswith(prefix):
            phrase = phrase[len(prefix):]
            break
    for prefix in ("i am not ", "i'm not ", "i do not feel ", "i don't feel ",
                   "i am no longer ", "i'm no longer ", "i no longer feel "):
        if phrase.startswith(prefix):
            label = phrase[len(prefix):].upper()
            return label if label in ("HAPPY", "SAD", "EXCITED", "FRUSTRATED") else None
    return None


def record_affect_correction(cur, *, user_id, instance_id, conversation_id,
                             turn_id, event_id, text):
    """Emotion-owned ingress read barrier; no mood or affect assertion.

    Exact authenticated input, scoped foreign keys and deferred historical
    revision trigger make this effective before an observer can catch up.
    """
    label = affect_correction_label(text)
    if label is None:
        return
    cur.execute("""INSERT INTO emotion_affect_corrections(
                       source_turn_id,user_id,instance_id,conversation_id,source_event_id,denied_label)
                   VALUES (%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(source_turn_id) DO NOTHING""",
                (turn_id,user_id,instance_id,conversation_id,event_id,label))


def contextual_reaction(*, classification: str, completed: bool) -> PersonaReaction | None:
    """Tentative mismatch, never a judgment of the person or a mood delta."""
    if classification != "UNEXPECTED":
        return None
    return PersonaReaction("POSITIVE_SURPRISE" if completed else "SUPPORTIVE_REAPPRAISAL")


def stage_contextual_reappraisal(cur, *, user_id, instance_id, comparison_id):
    """Record an Emotion appraisal of a newly staged Cognitive comparison.

    Called only on a successful new comparison insert, inside its optional
    savepoint before shared late validation. A stale prediction, revoked
    learning control or failed owner/lease check rolls this event back too.
    This is historical appraisal evidence, not live mood, expressed speech
    or independent corroboration. No new subscriber or cross-domain update.
    """
    cur.execute("""SELECT expectation_revision_id,outcome_turn_id,classification,completed
                   FROM cognitive_expectation_comparisons
                   WHERE comparison_id=%s AND user_id=%s AND instance_id=%s""",
                (comparison_id,user_id,instance_id))
    row = cur.fetchone()
    if row is None:
        raise ValueError("contextual appraisal outside comparison scope")
    reaction = contextual_reaction(classification=row["classification"],
                                   completed=row["completed"])
    if reaction is None:
        return
    write_domain_event(
        cur,user_id=user_id,instance_id=instance_id,domain="emotion",
        event_type="emotion.contextual_reappraisal.recorded.v1",
        source_id="emotion.contextual_reappraisal",trust_level="TRUSTED_PLATFORM",
        payload={"comparison_id":str(comparison_id),
                 "expectation_revision_id":str(row["expectation_revision_id"]),
                 "outcome_turn_id":str(row["outcome_turn_id"]),
                 "reaction":reaction.label,"mood_contributed":False,
                 "epistemic_status":"TENTATIVE"},
    )


def classify_emotional_cue(text:str) -> AffectSignal|None:
    """One explicit supported utterance, not a generic emotion classifier.

    No indirect, quoted, uncertain, question or sensitive category is
    automatically classified. Syntax is only a candidate signal.
    """
    if not 2<=len(text)<=120 or "\n" in text or "\r" in text:
        return None
    phrase=text.strip().replace("’","'").casefold()
    if any(c in phrase for c in ('"',"?",":",";","<",">","{","}")):
        return None
    return _SIGNALS.get(phrase.rstrip("!.").strip())


def appraise_emotional_cue(text: str) -> AppraisalDecision | None:
    """Conservative policy: self-reports do not automatically change mood.

    Explicit interaction feedback retains its bounded pilot contribution.
    No extra model call, learned preference, or inference about attachment.
    """
    signal = classify_emotional_cue(text)
    if signal is None:
        return None
    reactions = {
        "USER_POSITIVE": "WARMTH",
        "USER_NEGATIVE": "CONCERN",
        "USER_EXCITED": "ENTHUSIASM",
        "USER_FRUSTRATED": "CONCERN",
        "GRATITUDE": "APPRECIATION",
        "HELPFUL_FEEDBACK": "APPRECIATION",
        "UNHELPFUL_FEEDBACK": "REPAIR",
    }
    cue = (UserAffectCue(signal.user_label, signal.confidence)
           if signal.user_label is not None else None)
    mood = (MoodContribution(signal.valence_delta, signal.arousal_delta,
                             signal.engagement_delta)
            if cue is None else None)
    return AppraisalDecision(signal, cue, PersonaReaction(reactions[signal.kind]), mood)


def _clamp(value:float,low:float,high:float) -> float:
    return max(low,min(high,value))


def _decay(current:float,baseline:float,at:datetime,now:datetime)->float:
    seconds=max(0,(now-at).total_seconds())
    return baseline+(current-baseline)*exp(
        -log(2)*seconds/(_HALF_LIFE_HOURS*3600)
    )


_SIGNALS_BY_KIND={signal.kind:signal for signal in _SIGNALS.values()}


def _stored_precision(value):
    return float(Decimal(str(value)).quantize(Decimal("0.001"),rounding=ROUND_HALF_UP))


def effective_emotion_projection(cur,user_id,instance_id,state,fence,*,limit=None):
    """Reappraise historically applied, still eligible cues in source order.

    Preserve the admission watermark even if its contribution is withdrawn;
    a late historical delivery must not become a new current appraisal.
    Return None on a foreground replay-budget overflow (omit optional mood).
    """
    if state is None or state["last_source_at"] is None or projection_current(state,fence):
        return state
    cur.execute(
        """SELECT conversation_id,source_turn_id,source_turn_at,signal_kind,mood_contributed
           FROM emotion_appraisals WHERE user_id=%s AND instance_id=%s AND applied
           ORDER BY source_turn_at,appraisal_id LIMIT %s""",
        (user_id,instance_id,None if limit is None else limit+1),
    )
    rows=cur.fetchall()
    if limit is not None and len(rows)>limit:
        return None
    eligible=current_sources(cur,user_id,instance_id,rows)
    baselines=tuple(float(state["baseline_"+key]) for key in ("valence","arousal","engagement"))
    values=baselines
    previous=None
    for row in rows:
        if row["source_turn_id"] not in eligible:
            continue
        signal=_SIGNALS_BY_KIND[row["signal_kind"]]
        at=row["source_turn_at"]
        deltas=((signal.valence_delta,signal.arousal_delta,signal.engagement_delta)
                if row["mood_contributed"] else (0.0,0.0,0.0))
        values=tuple(_stored_precision(_clamp(
            _decay(value,base,previous or at,at)+delta,low,1))
            for value,base,delta,low in zip(values,baselines,deltas,(-1,0,0)))
        previous=at
    watermark=state["last_source_at"]
    values=tuple(_decay(value,base,previous or watermark,watermark)
                 for value,base in zip(values,baselines))
    return dict(state,**dict(zip(("valence","arousal","engagement"),values)))


def current_user_affect(cur,user_id,instance_id,now):
    # Select the latest historically applied cue first. If it is invalid,
    # abstain instead of making an older emotion the user's current feeling.
    cur.execute(
        """SELECT appraisal_id,user_affect_label,confidence,expires_at,source_turn_at,
                  conversation_id,source_turn_id
           FROM emotion_appraisals
           WHERE user_id=%s AND instance_id=%s AND applied
             AND user_affect_label IS NOT NULL AND expires_at>%s
           ORDER BY source_turn_at DESC,appraisal_id DESC LIMIT 1""",
        (user_id,instance_id,now),
    )
    cue=cur.fetchone()
    if cue is None or not source_current(cur,user_id,instance_id,
            cue["conversation_id"],cue["source_turn_id"]):
        return None
    # Candidate-first: suppress the latest matching estimate, never fall
    # back to older feelings. An invalidated correction cannot resurrect
    # the very estimate it previously made unsafe to use.
    cur.execute("""SELECT EXISTS(
                   SELECT 1 FROM emotion_affect_corrections c
                   JOIN conversation_turns t ON t.turn_id=c.source_turn_id
                     AND t.user_id=c.user_id AND t.instance_id=c.instance_id
                     AND t.conversation_id=c.conversation_id
                   WHERE c.user_id=%s AND c.instance_id=%s AND c.denied_label=%s
                     AND t.created_at>=%s AND t.created_at<=%s) AS corrected""",
                (user_id,instance_id,cue["user_affect_label"],cue["source_turn_at"],now))
    if cur.fetchone()["corrected"]:
        return None
    cur.execute("""SELECT 1 FROM emotion_admin_dismissals
                   WHERE user_id=%s AND instance_id=%s AND appraisal_id=%s""",
                (user_id,instance_id,cue["appraisal_id"]))
    return None if cur.fetchone() is not None else cue


def _dismiss_affect_in_transaction(cur,identity,change,request_id,audit):
    """Emotion owner: dismiss a current exact estimate, not the persona mood."""
    from .runtime import VersionConflict
    uid,iid=identity.user_id,identity.instance_id
    cur.execute("SELECT 1 FROM persona_emotion_state WHERE user_id=%s AND instance_id=%s FOR UPDATE",
                (uid,iid))
    if cur.fetchone() is None:
        raise PermissionDenied("affect target unavailable")
    cur.execute("SELECT clock_timestamp() AS now")
    cue=current_user_affect(cur,uid,iid,cur.fetchone()["now"])
    if cue is None or cue["appraisal_id"]!=change.target_id or change.expected_version!=1:
        raise VersionConflict("affect estimate is no longer current")
    event=write_domain_event(cur,user_id=uid,instance_id=iid,domain="emotion",
        event_type="emotion.affect.admin.dismissed.v1",source_id=identity.actor.source_id,
        trust_level="AUTHENTICATED_USER",correlation_id=request_id,
        payload={**audit,"appraisal_id":str(change.target_id),"review_version":2})
    cur.execute("""INSERT INTO emotion_admin_dismissals(user_id,instance_id,appraisal_id,request_id,event_id)
                   VALUES(%s,%s,%s,%s,%s)""",(uid,iid,change.target_id,request_id,event))
    return "DISMISSED",event,2


def observe_emotion_input(cur,event,source:dict) -> bool:
    """Emotion-owned update in P0's atomic DB-only delivery transaction."""
    decision=appraise_emotional_cue(source["input_text"])
    if decision is None:
        return False
    signal=decision.signal
    cur.execute(
        """INSERT INTO persona_emotion_state(user_id,instance_id)
           VALUES (%s,%s) ON CONFLICT(user_id,instance_id) DO NOTHING""",
        (event.user_id,event.instance_id),
    )
    cur.execute(
        """SELECT * FROM persona_emotion_state WHERE user_id=%s
           AND instance_id=%s FOR UPDATE""",
        (event.user_id,event.instance_id),
    )
    state=cur.fetchone()
    cur.execute(
        """SELECT 1 FROM emotion_appraisals WHERE source_event_id=%s
           AND user_id=%s AND instance_id=%s""",
        (event.event_id,event.user_id,event.instance_id),
    )
    if cur.fetchone() is not None:
        return False
    fence=capture_historical_read_fence(cur,event.user_id,event.instance_id)
    if not source_current(cur,event.user_id,event.instance_id,
                          source["conversation_id"],source["turn_id"]):
        return False
    state=effective_emotion_projection(cur,event.user_id,event.instance_id,state,fence)
    at=source["created_at"]
    previous=state["last_source_at"]
    applied=previous is None or at>previous
    mood_contributed=applied and decision.mood is not None
    delta=decision.mood or MoodContribution(0.0,0.0,0.0)
    if applied:
        old_at=previous or at
        valence=_clamp(
            _decay(float(state["valence"]),float(state["baseline_valence"]),
                   old_at,at)+delta.valence,-1,1,
        )
        arousal=_clamp(
            _decay(float(state["arousal"]),float(state["baseline_arousal"]),
                   old_at,at)+delta.arousal,0,1,
        )
        engagement=_clamp(
            _decay(float(state["engagement"]),float(state["baseline_engagement"]),
                   old_at,at)+delta.engagement,0,1,
        )
        cur.execute(
            """UPDATE persona_emotion_state SET version=version+1,
               valence=%s,arousal=%s,engagement=%s,last_source_at=%s,
               evidence_revision=%s,evidence_next_expiry=%s,
               updated_at=clock_timestamp()
               WHERE user_id=%s AND instance_id=%s""",
            (valence,arousal,engagement,at,fence.revision,fence.next_expiry,
             event.user_id,event.instance_id),
        )
    event_id=write_domain_event(
        cur,user_id=event.user_id,instance_id=event.instance_id,
        domain="emotion",event_type="emotion.appraisal.recorded.v1",
        source_id=EMOTION_CONSUMER,trust_level="TRUSTED_PLATFORM",
        payload={
            "source_turn_id":str(source["turn_id"]),"kind":signal.kind,
            "applied":applied,"tentative":True,
            "mood_contributed":mood_contributed,
        },
        causation_id=event.event_id,
    )
    cue=decision.user_affect
    expires=(at+timedelta(hours=4)) if cue else None
    cur.execute(
        """INSERT INTO emotion_appraisals(
             appraisal_id,user_id,instance_id,conversation_id,source_turn_id,
             source_event_id,event_id,source_turn_at,source_quote,signal_kind,
             user_affect_label,confidence,expires_at,applied,state_version,mood_contributed
           ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (uuid4(),event.user_id,event.instance_id,source["conversation_id"],
         source["turn_id"],event.event_id,event_id,at,
         source["input_text"],signal.kind,cue.label if cue else None,
         signal.confidence,expires,applied,
         state["version"]+1 if applied else state["version"],mood_contributed),
    )
    require_historical_read_fence(cur,event.user_id,event.instance_id,fence)
    return applied


def read_emotion_state(
    connection:Connection,actor:TrustedActor,instance_id:UUID,
    *,at:datetime|None=None,
)->EmotionSnapshot:
    """Derived decay on read, never a write or an inferred user fact."""
    require_idle(connection)
    _require_actor(actor)
    now=at or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("emotion snapshot requires timezone-aware date")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
            (actor.user_id,instance_id),
        )
        if cur.fetchone() is None:
            raise PermissionDenied("emotion snapshot outside authenticated persona scope")
        fence=capture_historical_read_fence(cur,actor.user_id,instance_id)
        cur.execute(
            """SELECT * FROM persona_emotion_state
               WHERE user_id=%s AND instance_id=%s""",
            (actor.user_id,instance_id),
        )
        state=effective_emotion_projection(cur,actor.user_id,instance_id,cur.fetchone(),fence)
        user_cue=current_user_affect(cur,actor.user_id,instance_id,now)
        require_historical_read_fence(cur,actor.user_id,instance_id,fence)
    baseline=(float(state["baseline_valence"]),
              float(state["baseline_arousal"]),
              float(state["baseline_engagement"])) if state else _BASELINE
    values=tuple(
        _decay(float(state[key]),base,state["last_source_at"],now)
        if state and state["last_source_at"] else base
        for key,base in zip(("valence","arousal","engagement"),baseline)
    )
    return EmotionSnapshot(
        user_id=actor.user_id,instance_id=instance_id,
        version=state["version"] if state else 0,
        valence=round(values[0],3),arousal=round(values[1],3),
        engagement=round(values[2],3),
        baseline_valence=baseline[0],baseline_arousal=baseline[1],
        baseline_engagement=baseline[2],
        last_source_at=state["last_source_at"] if state else None,
        tentative_user_affect=user_cue["user_affect_label"] if user_cue else None,
        affect_confidence=float(user_cue["confidence"]) if user_cue else None,
        affect_expires_at=user_cue["expires_at"] if user_cue else None,
    )

def _reappraise_retention_projection(cur,user_id,instance_id,expected_version,*,apply=False):
    """Owner-mediated bounded replay of eligible, originally applied cues.

    Caller has checked scoped retention review and fresh confirmation. No
    baseline, admission watermark, historical cue, or user-affect rewrite.
    """
    from .runtime import VersionConflict
    cur.execute("""SELECT * FROM persona_emotion_state WHERE user_id=%s AND instance_id=%s"""
                +(" FOR UPDATE NOWAIT" if apply else ""),(user_id,instance_id))
    state=cur.fetchone()
    if state is None or state["version"]!=expected_version:
        raise VersionConflict("Emotion projection version changed")
    fence=capture_historical_read_fence(cur,user_id,instance_id)
    if projection_current(state,fence):
        raise VersionConflict("Emotion projection already current")
    rebuilt=effective_emotion_projection(cur,user_id,instance_id,state,fence,limit=256)
    if rebuilt is None:
        raise VersionConflict("Emotion reappraisal replay bound reached")
    if apply:
        require_historical_read_fence(cur,user_id,instance_id,fence)
        cur.execute("""UPDATE persona_emotion_state SET version=version+1,
            valence=%s,arousal=%s,engagement=%s,evidence_revision=%s,evidence_next_expiry=%s,
            updated_at=clock_timestamp()
            WHERE user_id=%s AND instance_id=%s AND version=%s""",
            (rebuilt["valence"],rebuilt["arousal"],rebuilt["engagement"],fence.revision,
             fence.next_expiry,user_id,instance_id,expected_version))
        if cur.rowcount!=1:
            raise VersionConflict("Emotion reappraisal lost version fence")
    return {"previous_version":expected_version,"final_version":expected_version+1,
            "historical_revision":fence.revision,"next_expiry":fence.next_expiry,
            "outcome":"REAPPRAISED","owner_event_id":None}
