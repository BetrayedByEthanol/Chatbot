"""Relationship-owned, bounded reversible approach suitability.

V1 learns only from repeated comparable, independently delivered and
explicitly attributed text reports. No personality/weight/preference write,
no experiment, no generalization to other requests, no additional model.
"""
from datetime import timedelta
from hashlib import sha256
import re
from uuid import uuid4

from psycopg.rows import dict_row

from .affect_events import write_domain_event
from .approach_contracts import ApproachProjection
from .approach_evidence import describe_approach
from .approach_feedback import classify_approach_feedback,attribute_feedback
from .contracts import TrustedActor
from .conversation_contracts import StaleHistoricalContext
from .learning_control_contracts import PredictiveFence
from .operation_contracts import require_idle
from .predictive_admission import capture_predictive_fence,require_predictive_fence
from .runtime import PermissionDenied


METHOD_VERSION=1
EVIDENCE_WINDOW=timedelta(days=30)
CANDIDATE_LIMIT=64
_TARGETS=("RESPONSE_LENGTH","RESPONSE_STRUCTURE")
_BANDS=("SHORT","MEDIUM","LONG")
# Direct style/detail instructions win, including requests whose meaning
# cannot be resolved by this narrow lexical pilot. No semantic expansion.
_STYLE=re.compile(r"\b(?:brief(?:ly)?|concise|short(?:er)?|long(?:er)?|detail(?:ed|s)?|"
                  r"numbered|list|bullets?|step[- ]by[- ]step|paragraphs?|sentences?|"
                  r"comprehensive|thorough(?:ly)?|summary|summarize)\b",re.I)


def request_context(text):
    """Exact persisted input digest, not a topic classifier or user trait."""
    kind=describe_approach(text,"x").request_kind
    if kind=="UNKNOWN" or _STYLE.search(text):
        return None
    from .response_decisions import decide_response
    if decide_response(text).route!="MODEL":
        return None
    return kind,sha256(text.encode("utf-8")).hexdigest()


def supported_choice(newest,previous):
    """Two consistent, independently sourced reports; no averaging or scores.

    The same exact request is checked by the owner query. Require separate
    conversations and different delivered text digests, the same observed
    approach dimension and same explicit report direction/outcome. One
    contrary report immediately makes the latest pair inconclusive.
    """
    if previous is None:
        return None
    if (newest["conversation_id"]==previous["conversation_id"]
            or newest["response_sha256"]==previous["response_sha256"]):
        return None
    for key in ("reported_target","outcome","direction"):
        if newest[key]!=previous[key]:
            return None
    if newest["attribution_status"]!="ATTRIBUTED" or previous["attribution_status"]!="ATTRIBUTED":
        return None
    if newest["reported_target"]=="RESPONSE_LENGTH":
        band=newest["length_band"]
        if band!=previous["length_band"] or band not in _BANDS:
            return None
        if newest["outcome"]=="POSITIVE":
            return band
        if newest["outcome"]=="NEGATIVE":
            index=_BANDS.index(band)
            shift={"SHORTER":-1,"LONGER":1}.get(newest["direction"])
            if shift is not None and 0<=index+shift<len(_BANDS):
                return _BANDS[index+shift]
    elif newest["reported_target"]=="RESPONSE_STRUCTURE":
        structure=newest["structure"]
        if structure!=previous["structure"] or structure not in ("NUMBERED_LIST","NO_NUMBERED_LIST"):
            return None
        if newest["outcome"]=="POSITIVE":
            return structure
        if newest["outcome"]=="NEGATIVE" and structure=="NUMBERED_LIST":
            return "NO_NUMBERED_LIST"
    return None


def stage_suitability_revision(cur,event,source):
    """Relationship observer holds owner state lock and selection SHARE.

    Stage one immutable revision before its existing late Memory fence.
    Latest two raw candidates first (bounded last 64 per target, then exact
    request/receipt order); invalid or contradictory candidates never revive
    a previous revision. An older delayed report outside the latest pair
    has no effect. Output locks the previous revision, not the state row.
    """
    uid,iid=event.user_id,event.instance_id
    cur.execute("""SELECT f.*,t.input_text
                   FROM current_relationship_approach_feedback f
                   JOIN conversation_turns t ON t.turn_id=f.source_turn_id
                     AND t.user_id=f.user_id AND t.instance_id=f.instance_id
                   WHERE f.user_id=%s AND f.instance_id=%s AND f.feedback_turn_id=%s
                     AND f.origin='MODEL_FINAL' AND f.request_kind<>'UNKNOWN'
                     AND f.reported_target IN ('RESPONSE_LENGTH','RESPONSE_STRUCTURE')
                     AND f.attribution_status IN ('ATTRIBUTED','CONTRADICTORY')""",
                (uid,iid,source["turn_id"]))
    incoming=cur.fetchone()
    if incoming is None:
        return None
    context=request_context(incoming["input_text"])
    if context is None or context[0]!=incoming["request_kind"]:
        return None
    kind,digest=context
    gen=incoming["reset_generation"]
    target=incoming["reported_target"]
    cur.execute("""SELECT * FROM relationship_approach_suitability_revisions
                   WHERE user_id=%s AND instance_id=%s AND reset_generation=%s
                     AND context_digest=%s AND target=%s
                   ORDER BY version DESC LIMIT 1 FOR NO KEY UPDATE""",
                (uid,iid,gen,digest,target))
    prior=cur.fetchone()
    cur.execute("""WITH candidates AS MATERIALIZED (
                      SELECT * FROM relationship_approach_feedback
                      WHERE user_id=%s AND instance_id=%s AND reset_generation=%s
                        AND reported_target=%s AND attribution_status IN ('ATTRIBUTED','CONTRADICTORY')
                        AND recorded_at>clock_timestamp()-interval '720 hours'
                      ORDER BY recorded_at DESC,feedback_turn_id LIMIT %s
                   )
                   SELECT f.*,o.length_band,o.structure,o.response_sha256,o.source_turn_id,
                          ft.created_at AS feedback_at,
                          (SELECT count(*) FROM candidates) AS candidate_count,
                          EXISTS(SELECT 1 FROM approach_feedback_point_current(f.user_id, f.instance_id, f.feedback_turn_id) valid
                              WHERE valid.feedback_turn_id=f.feedback_turn_id
                                AND valid.user_id=f.user_id AND valid.instance_id=f.instance_id) AS current
                   FROM candidates f
                   JOIN conversation_approach_observations o ON o.response_id=f.response_id
                     AND o.user_id=f.user_id AND o.instance_id=f.instance_id
                   JOIN conversation_turns t ON t.turn_id=o.source_turn_id
                     AND t.user_id=f.user_id AND t.instance_id=f.instance_id
                   JOIN conversation_turns ft ON ft.turn_id=f.feedback_turn_id
                     AND ft.user_id=f.user_id AND ft.instance_id=f.instance_id
                   WHERE o.origin='MODEL_FINAL' AND o.request_kind=%s AND t.input_text=%s
                   ORDER BY ft.created_at DESC,f.feedback_turn_id DESC LIMIT 2""",
                (uid,iid,gen,target,CANDIDATE_LIMIT+1,kind,incoming["input_text"]))
    rows=cur.fetchall()
    if not rows:
        return None
    overflow=rows[0]["candidate_count"]>CANDIDATE_LIMIT
    if overflow:
        # Never choose a favorable pair when the bounded candidate window
        # may have hidden a newer contrary report. Suppress this context.
        rows=[dict(incoming,feedback_at=source["created_at"])]
    elif source["turn_id"] not in {r["feedback_turn_id"] for r in rows}:
        return None
    newest=rows[0]
    previous=rows[1] if len(rows)==2 else None
    if not overflow and prior is not None and newest["feedback_at"]<prior["newest_feedback_at"]:
        return None
    choice=(supported_choice(newest,previous)
            if not overflow and all(r["current"] for r in rows) else None)
    expiry=min(r["feedback_at"] for r in rows)+EVIDENCE_WINDOW
    cur.execute("SELECT clock_timestamp() AS now")
    if expiry<=cur.fetchone()["now"]:
        choice=None
    revision=uuid4()
    version=1 if prior is None else prior["version"]+1
    event_id=write_domain_event(
        cur,user_id=uid,instance_id=iid,domain="relationship",
        event_type="relationship.approach_suitability.revised.v1",
        source_id="relationship.approach_suitability.v1",trust_level="TRUSTED_PLATFORM",
        causation_id=event.event_id,
        payload={"revision_id":str(revision),"version":version,"target":target,
                 "choice":choice,"feedback_ids":[str(r["feedback_turn_id"]) for r in rows],
                 "method_version":METHOD_VERSION,"epistemic_status":"TENTATIVE" if choice else "ABSTAIN"},
    )
    cur.execute("""INSERT INTO relationship_approach_suitability_revisions(
                      revision_id,user_id,instance_id,reset_generation,control_version,
                      context_digest,request_kind,target,version,method_version,choice,
                      newest_feedback_id,second_feedback_id,newest_feedback_at,expires_at,event_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (revision,uid,iid,gen,incoming["control_version"],digest,kind,target,version,
                 METHOD_VERSION,choice,newest["feedback_turn_id"],
                 previous["feedback_turn_id"] if previous else None,
                 newest["feedback_at"],expiry,event_id))
    return revision if choice is not None else None


def require_suitability_basis(cur,user_id,instance_id,revision_id):
    """Late owner check: the complete pair must still be eligible at commit."""
    cur.execute("SELECT approach_suitability_basis_current(%s,%s,%s) AS current",
                (user_id,instance_id,revision_id))
    if not cur.fetchone()["current"]:
        raise StaleHistoricalContext("approach suitability evidence changed before commit")


def record_approach_correction(cur,*,user_id,instance_id,conversation_id,turn_id,
                               event_id,sequence,generation,source_at,text):
    """Authenticated ingress, existing conversation lock; only read barriers.

    Recognize explicit global length preferences and exact adjacent negative
    or contradictory approach feedback, including on an actually delivered
    adapted text reply. Adapted replies never enter positive evidence in V1.
    A veto on an adapted reply or global preference requires a fresh pair;
    ordinary negative feedback's barrier can be superseded by its own owner
    revision. No historical guessing or retroactive mood/learning write.
    """
    from .relationship_state import explicit_communication_preference
    preference=explicit_communication_preference(text)
    signal=classify_approach_feedback(text)
    global_boundary=preference is not None and preference[0]=="RESPONSE_LENGTH"
    if not global_boundary and (signal is None or signal.target not in _TARGETS
                                or signal.outcome not in ("NEGATIVE","CONTRADICTORY")):
        return
    cur.execute("""SELECT 1 FROM predictive_learning_controls
                   WHERE user_id=%s AND instance_id=%s""",(user_id,instance_id))
    if cur.fetchone() is None:
        return
    response_id=None
    if global_boundary:
        digest,target,fresh=None,"ALL",True
    else:
        cur.execute("""SELECT t.input_text,r.response_text,r.response_id,
                              l.approach_revision_id,o.response_id AS observation_id
                       FROM conversation_turns t
                       JOIN conversation_responses r ON r.turn_id=t.turn_id
                         AND r.user_id=t.user_id AND r.instance_id=t.instance_id
                         AND r.conversation_id=t.conversation_id
                       LEFT JOIN conversation_response_lineage l ON l.response_id=r.response_id
                         AND l.user_id=r.user_id AND l.instance_id=r.instance_id
                       LEFT JOIN conversation_approach_observations o ON o.response_id=r.response_id
                         AND o.user_id=r.user_id AND o.instance_id=r.instance_id
                       WHERE t.user_id=%s AND t.instance_id=%s AND t.conversation_id=%s
                         AND t.sequence=%s AND t.selection_generation=%s
                         AND r.selection_generation=%s AND r.delivery_status='DELIVERED'
                         AND r.delivered_at<%s
                         AND (l.approach_revision_id IS NOT NULL OR o.response_id IS NOT NULL)
                         AND NOT EXISTS (SELECT 1 FROM speech_clips s WHERE s.response_id=r.response_id)
                         AND NOT EXISTS (SELECT 1 FROM conversation_assistant_followups f
                             WHERE f.user_id=t.user_id AND f.instance_id=t.instance_id
                               AND f.conversation_id=t.conversation_id
                               AND f.delivered_at>=r.delivered_at AND f.delivered_at<=%s)""",
                    (user_id,instance_id,conversation_id,sequence-1,generation,generation,source_at,source_at))
        row=cur.fetchone()
        if row is None:
            return
        context=request_context(row["input_text"])
        if context is None:
            return
        desc=describe_approach(row["input_text"],row["response_text"])
        result=attribute_feedback(signal,length_band=desc.length_band,structure=desc.structure)
        if result.attribution_status=="UNKNOWN":
            return
        response_id=row["response_id"]
        digest,target,fresh=context[1],result.reported_target,row["approach_revision_id"] is not None
    cur.execute("""INSERT INTO relationship_approach_corrections(
                      source_turn_id,user_id,instance_id,conversation_id,source_event_id,response_id,
                      context_digest,target,source_at,requires_fresh_pair)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(source_turn_id) DO NOTHING""",
                (turn_id,user_id,instance_id,conversation_id,event_id,response_id,digest,target,source_at,fresh))


_HINTS={
    "SHORT":"Prefer a concise, complete answer when suitable; keep necessary details.",
    "MEDIUM":"Prefer a moderate level of detail when suitable; keep the answer complete.",
    "LONG":"Consider a fuller explanation when useful; avoid padding.",
    "NUMBERED_LIST":"Consider clear numbered steps when useful for this request.",
    "NO_NUMBERED_LIST":"Prefer clear prose when useful; use numbered steps if necessary or requested.",
}


def _projection_current(cur,user_id,instance_id,p):
    f=p.fence
    cur.execute("""SELECT approach_projection_current(%s,%s,%s,%s,%s::uuid[],%s,%s) AS current""",
                (user_id,instance_id,f.control_version,f.reset_generation,list(f.source_turn_ids),
                 p.revision_id,p.current_turn_id))
    return cur.fetchone()["current"]


def prepare_approach_projection(cur,user_id,instance_id,turn_id,text,*,max_chars):
    """One optional fixed hint, exact request, no budget displacement.

    Nonmatching requests do no DB work. Select latest revision per target
    before testing eligibility; do not fall back to superseded revisions.
    Existing explicit preferences and current user request win.
    """
    if max_chars<220:
        return None
    context=request_context(text)
    if context is None:
        return None
    kind,digest=context
    cur.execute("""WITH latest AS MATERIALIZED (
                      SELECT DISTINCT ON (s.target) s.*
                      FROM relationship_approach_suitability_revisions s
                      JOIN predictive_learning_controls c ON c.user_id=s.user_id AND c.instance_id=s.instance_id
                        AND c.learning_enabled AND c.reset_generation=s.reset_generation
                      WHERE s.user_id=%s AND s.instance_id=%s AND s.context_digest=%s AND s.request_kind=%s
                      ORDER BY s.target,s.version DESC
                   )
                   SELECT s.*,a.source_turn_id AS first_source,b.source_turn_id AS second_source
                   FROM latest s
                   JOIN relationship_approach_feedback f ON f.feedback_turn_id=s.newest_feedback_id
                     AND f.user_id=s.user_id AND f.instance_id=s.instance_id
                   JOIN relationship_approach_feedback g ON g.feedback_turn_id=s.second_feedback_id
                     AND g.user_id=s.user_id AND g.instance_id=s.instance_id
                   JOIN conversation_approach_observations a ON a.response_id=f.response_id
                     AND a.user_id=f.user_id AND a.instance_id=f.instance_id
                   JOIN conversation_approach_observations b ON b.response_id=g.response_id
                     AND b.user_id=g.user_id AND b.instance_id=g.instance_id
                   WHERE approach_suitability_usable(s.user_id,s.instance_id,s.revision_id)
                   ORDER BY s.target LIMIT 1""",(user_id,instance_id,digest,kind))
    row=cur.fetchone()
    if row is None:
        return None
    hint=("Optional tentative presentation guidance for this exact request, not a saved preference. "
          "Current user instructions and accuracy take precedence. "+_HINTS[row["choice"]])
    if len(hint)>max_chars:
        return None
    ids=tuple(dict.fromkeys((turn_id,row["newest_feedback_id"],row["second_feedback_id"],
                            row["first_source"],row["second_source"])))
    if len(ids)!=5:
        return None
    f=capture_predictive_fence(cur,user_id,instance_id,ids)
    if f is None or f.reset_generation!=row["reset_generation"]:
        return None
    expiry=min(x for x in (f.next_expiry,row["expires_at"]) if x is not None)
    bounded=PredictiveFence(f.control_version,f.reset_generation,f.source_turn_ids,
                            f.historical_revision,expiry)
    projection=ApproachProjection(row["revision_id"],turn_id,bounded,hint)
    return projection if _projection_current(cur,user_id,instance_id,projection) else None


def lock_approach_revision(cur,user_id,instance_id,revision_id):
    """Output takes the exact predecessor SHARE before Memory/Governance.

    Owner revisions lock the latest predecessor NO KEY UPDATE before insert.
    A concurrent new revision cannot become current between check and commit.
    No lock on an unrelated Relationship interaction or across inference.
    """
    cur.execute("""SELECT 1 FROM relationship_approach_suitability_revisions
                   WHERE user_id=%s AND instance_id=%s AND revision_id=%s FOR SHARE""",
                (user_id,instance_id,revision_id))
    if cur.fetchone() is None:
        raise StaleHistoricalContext("approach revision unavailable")


def require_approach_projection(cur,user_id,instance_id,projection):
    """Caller holds the pinned revision lock before any Memory fence."""
    require_predictive_fence(cur,user_id,instance_id,projection.fence)
    if not _projection_current(cur,user_id,instance_id,projection):
        raise StaleHistoricalContext("approach suitability no longer eligible")


def inspect_approach_suitability(connection,actor,instance_id,*,limit=20):
    """Scoped local metadata review; no raw request or feedback text export."""
    require_idle(connection)
    if type(actor) is not TrustedActor or actor.application_session_id is not None:
        raise PermissionDenied("approach suitability inspection requires local authenticated user")
    if not 1<=limit<=100:
        raise ValueError("invalid suitability inspection limit")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
                    (actor.user_id,instance_id))
        if cur.fetchone() is None:
            raise PermissionDenied("suitability outside authenticated scope")
        cur.execute("""WITH candidates AS MATERIALIZED (
                      SELECT * FROM relationship_approach_suitability_revisions
                      WHERE user_id=%s AND instance_id=%s
                      ORDER BY created_at DESC,revision_id LIMIT %s
                   )
                   SELECT revision_id,request_kind,target,version,reset_generation,
                          choice,newest_feedback_id,second_feedback_id,expires_at,created_at,
                          approach_suitability_usable(user_id,instance_id,revision_id) AS usable
                   FROM candidates ORDER BY created_at DESC,revision_id""",
                    (actor.user_id,instance_id,limit))
        return tuple(dict(row) for row in cur.fetchall())
