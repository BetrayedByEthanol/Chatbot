"""Bounded Goal evidence projection for one private method.

Only an exact authenticated scope approval can exclude an obstacle from a
different variant's review. Historical variant identity stays meaningful
across revisions; unknown/withdrawn scope never means unrelated.
"""
import hashlib
import json
from uuid import UUID

from .goal_contribution import _pins_current
from .procedure_contracts import ProcedureObstacleEvidence
from .workflow_evidence import source_current

MAX_OBSTACLES=16


def _scope(cur,goal,row,source_valid):
    payload=row["payload"]
    if not isinstance(payload,dict):
        return "UNRESOLVED_SCOPE",None
    if "affected_method" not in payload and "scope_approval_turn_id" not in payload:
        return "GOAL_WIDE",None
    try:
        method=payload["affected_method"]
        if set(method)!={"variant_id","variant_revision"}:
            return "UNRESOLVED_SCOPE",None
        variant=UUID(method["variant_id"])
        revision=method["variant_revision"]
        approval=UUID(payload["scope_approval_turn_id"])
        if type(revision) is not int or revision<1:
            return "UNRESOLVED_SCOPE",None
    except (ValueError,TypeError,KeyError,AttributeError):
        return "UNRESOLVED_SCOPE",None
    if (not source_valid or approval==row["source_turn_id"]
            or row["event_type"]!="goal.evidence.recorded.v1"
            or row["trust_level"]!="AUTHENTICATED_USER"
            or payload.get("goal_id")!=str(goal["goal_id"])
            or payload.get("evidence_id")!=str(row["evidence_id"])
            or payload.get("goal_version")!=row["goal_version"]
            or payload.get("source_turn_id")!=str(row["source_turn_id"])
            or payload.get("kind")!="OBSTACLE"
            or not source_current(cur,goal["user_id"],goal["instance_id"],
                                  row["source_conversation_id"],row["source_turn_id"],approval)):
        return "UNRESOLVED_SCOPE",None
    cur.execute(
        """SELECT 1 FROM personalized_procedures v
           JOIN personalized_procedure_revisions r
             ON r.variant_id=v.variant_id AND r.user_id=v.user_id
             AND r.instance_id=v.instance_id AND r.revision=%s
           WHERE v.variant_id=%s AND v.goal_id=%s
             AND v.user_id=%s AND v.instance_id=%s""",
        (revision,variant,goal["goal_id"],goal["user_id"],goal["instance_id"]))
    return ("AFFECTED_METHOD",variant) if cur.fetchone() else ("UNRESOLVED_SCOPE",None)


def obstacle_context(cur,goal,variant):
    """Return all relevant retained obstacles, or None on inventory overflow.

    Source withdrawal is represented, never silently dropped or exposed as
    current text. The bound applies before relevance filtering, so an
    over-budget inventory cannot yield a truncated positive decision.
    """
    cur.execute(
        """SELECT g.evidence_id,g.goal_version,g.source_conversation_id,
                  g.source_turn_id,g.source_quote,e.event_type,e.trust_level,e.payload
           FROM goal_evidence g JOIN events e ON e.event_id=g.event_id
             AND e.user_id=g.user_id AND e.instance_id=g.instance_id
           WHERE g.goal_id=%s AND g.user_id=%s AND g.instance_id=%s
             AND g.evidence_kind='OBSTACLE'
           ORDER BY g.goal_version,g.evidence_id LIMIT %s""",
        (goal["goal_id"],goal["user_id"],goal["instance_id"],MAX_OBSTACLES+1))
    rows=cur.fetchall()
    if len(rows)>MAX_OBSTACLES:
        return None
    result=[]
    for row in rows:
        valid=_pins_current(cur,goal,(row["evidence_id"],),require_latest=False)
        scope,target=_scope(cur,goal,row,valid)
        if scope=="AFFECTED_METHOD" and target!=variant["variant_id"]:
            continue
        result.append(ProcedureObstacleEvidence(
            evidence_id=row["evidence_id"],goal_version=row["goal_version"],
            scope=scope,source_current=valid,
            user_reported_quote=row["source_quote"] if valid else None))
    return tuple(result)


def obstacle_digest(context):
    if context is None:
        return None
    data=[item.model_dump(mode="json") for item in context]
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":"),
                                     ensure_ascii=False).encode()).hexdigest()


def latest_relevant_report(cur,goal,context,version):
    """Latest non-obstacle testimony or relevant obstacle at review version."""
    cur.execute(
        """SELECT evidence_id,goal_version FROM goal_evidence
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s
             AND goal_version<=%s AND evidence_kind<>'OBSTACLE'
           ORDER BY goal_version DESC,evidence_id LIMIT 1""",
        (goal["goal_id"],goal["user_id"],goal["instance_id"],version))
    row=cur.fetchone()
    choices=[(x.goal_version,x.evidence_id) for x in context if x.goal_version<=version]
    if row:
        choices.append((row["goal_version"],row["evidence_id"]))
    return max(choices)[1] if choices else None


def legacy_context_covered(context,version,report):
    """Legacy approval names exact Goal version and only its latest report.

    Keep the old single-current-Goal-wide-obstacle path; never let a newer
    progress report stand in for explicit review of earlier obstacles.
    """
    if context is None:
        return False
    if not context:
        return True
    return (len(context)==1 and context[0].goal_version<=version
            and context[0].scope=="GOAL_WIDE" and context[0].source_current
            and context[0].evidence_id==report)
