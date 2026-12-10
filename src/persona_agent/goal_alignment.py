"""Goal-owned, read-only contribution proof for ALIGN-01 and P0.

Delegation proves a contribution to an approved parent, not an AGENT grant.
Every edge must be supported by its actual Goal owner acceptance record.
No model inference, writes, new permission or reconstruction from prose.
"""
from uuid import UUID

from pydantic import ValidationError

from .goal_decomposition_contracts import (
    ProposeDerivedSubgoalCommand,proven_count_milestone,proposal_digest,verified_count_measure,
)
from .goal_delegation_contracts import milestone_fields,weekly_walk_target
from .goal_semantic_review_contracts import SemanticSubgoalFinding
from .workflow_evidence import source_current
from .goal_provenance import inherited_approval,delegated_payload_matches


_MAX_DEPTH=5
_COUNT_SOURCE_IDS=("goal.decomposition.v1","goal.autonomous.evaluator")


def _event(cur,uid,iid,event_id):
    cur.execute(
        """SELECT event_type,trust_level,source_id,payload FROM events
           WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
        (event_id,uid,iid),
    )
    return cur.fetchone()


def _is_event(row,kind,trust,source_ids=None):
    return bool(row and row["event_type"]==kind and row["trust_level"]==trust
                and (source_ids is None or row["source_id"] in source_ids)
                and isinstance(row["payload"],dict))


def _uuid(value):
    try:
        return UUID(value)
    except (ValueError,TypeError,AttributeError):
        return None


def _proposal_sources_current(cur,uid,iid,proposal):
    # Reuse the deployed owner predicate, including legacy NULL policy.
    cur.execute("SELECT goal_proposal_evidence_current(%s,%s,%s) AS eligible",
                (uid,iid,proposal["proposal_id"]))
    if not cur.fetchone()["eligible"]:
        return False
    pins=proposal["input_evidence_ids"]
    if pins is None:
        return True
    if len(pins)>3 or len(set(pins))!=len(pins):
        return False
    # Use the same stronger raw-source/Memory eligibility as Task/Procedure
    # grants. These are exact evidence IDs, not semantic similarity.
    cur.execute(
        """SELECT source_conversation_id,source_turn_id FROM goal_evidence
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s
             AND evidence_id=ANY(%s::uuid[])
             AND goal_report_reference_current(user_id,instance_id,goal_id,evidence_id)""",
        (proposal["parent_goal_id"],uid,iid,list(pins)),
    )
    rows=cur.fetchall()
    return len(rows)==len(pins) and all(source_current(
        cur,uid,iid,row["source_conversation_id"],row["source_turn_id"]) for row in rows)


def _proposal_matches(cur,uid,iid,child,parent,creation):
    pid=_uuid(creation.get("proposal_id"))
    if pid is None:
        return None
    cur.execute(
        """SELECT * FROM goal_subgoal_proposals
           WHERE proposal_id=%s AND user_id=%s AND instance_id=%s
             AND proposed_goal_id=%s AND parent_goal_id=%s""",
        (pid,uid,iid,child["goal_id"],parent["goal_id"]),
    )
    p=cur.fetchone()
    if (p is None or p["status"]!="ACCEPTED"
        or p["accepted_goal_event_id"]!=child["created_event_id"]
        or p["source_parent_event_id"]!=parent["created_event_id"]
        or p["expected_parent_version"]!=creation.get("parent_version")
        or parent["version"]<=p["expected_parent_version"]
        or any(p[key]!=child[key] for key in ("desired_outcome","success_criterion","horizon"))
        or child["title"]!=p["desired_outcome"]):
        return None
    proof=_event(cur,uid,iid,p["created_event_id"])
    if not _is_event(proof,"goal.subgoal.proposed.v1","TRUSTED_PLATFORM",_COUNT_SOURCE_IDS):
        return None
    data=proof["payload"]
    expected_status=("ACCEPTED" if p["decision_method"]=="DETERMINISTIC_COUNT_MILESTONE"
                     else "PENDING_REVIEW")
    if not (data.get("proposal_id")==str(pid)
        and data.get("proposed_goal_id")==str(child["goal_id"])
        and data.get("parent_goal_id")==str(parent["goal_id"])
        and data.get("source_parent_event_id")==str(parent["created_event_id"])
        and data.get("parent_version")==p["expected_parent_version"]
        and data.get("decision_method")==p["decision_method"]
        and data.get("status")==expected_status
        and data.get("authorizes_execution") is False):
        return None
    # Recompute the already-established proposal identity; this does not
    # introduce a new approval or accept a modified proposal.
    try:
        cmd=ProposeDerivedSubgoalCommand(
            instance_id=iid,expected_generation=1,idempotency_key="alignment-read",
            proposal_id=pid,proposed_goal_id=child["goal_id"],parent_goal_id=parent["goal_id"],
            expected_parent_version=p["expected_parent_version"],
            source_parent_event_id=p["source_parent_event_id"],
            title=p["title"],desired_outcome=p["desired_outcome"],
            success_criterion=p["success_criterion"],horizon=p["horizon"],
            contribution_note=p["contribution_note"],
        )
    except ValidationError:
        return None
    measure=(verified_count_measure(p["desired_outcome"],p["success_criterion"])
             if p["decision_method"]=="DETERMINISTIC_COUNT_MILESTONE" else None)
    if p["proposal_digest"]!=proposal_digest(cmd,accepted_measure=measure):
        return None
    return p


def _review_matches(cur,uid,iid,child,parent,creation,proposal):
    rid=_uuid(creation.get("review_id"))
    if rid is None or creation.get("review_method_version")!="mvp03a3.semantic.v1":
        return False
    cur.execute(
        """SELECT * FROM goal_subgoal_semantic_reviews
           WHERE review_id=%s AND proposal_id=%s AND user_id=%s AND instance_id=%s
             AND parent_goal_id=%s""",
        (rid,proposal["proposal_id"],uid,iid,parent["goal_id"]),
    )
    review=cur.fetchone()
    if (review is None or review["finding"]!="ALIGNED" or review["owner_decision"]!="ACCEPTED"
        or review["review_method_version"]!="mvp03a3.semantic.v1"
        or review["reviewed_parent_version"]!=proposal["expected_parent_version"]
        or review["source_parent_event_id"]!=parent["created_event_id"]
        or review["accepted_goal_event_id"]!=child["created_event_id"]):
        return False
    event=_event(cur,uid,iid,review["event_id"])
    if not _is_event(event,"goal.subgoal.reviewed.v1","TRUSTED_PLATFORM",("goal.semantic_review.v1",)):
        return False
    p=event["payload"]
    if not (p.get("review_id")==str(rid)
        and p.get("proposal_id")==str(proposal["proposal_id"])
        and p.get("parent_goal_id")==str(parent["goal_id"])
        and p.get("parent_version")==review["reviewed_parent_version"]
        and p.get("finding")=="ALIGNED" and p.get("owner_decision")=="ACCEPTED"
        and p.get("method")==review["review_method_version"]
        and p.get("model_id")==review["model_id"]
        and p.get("authorizes_execution") is False):
        return False
    # Reapply only the existing deterministic owner checks to the saved
    # finding. No new model call and no independent causal-proof claim.
    flags=review["evaluation_flags"]
    if not isinstance(flags,dict):
        return False
    try:
        finding=SemanticSubgoalFinding.model_validate({
            **flags,"alignment":review["finding"],
            "parent_evidence_quote":review["parent_evidence_quote"],
            "child_evidence_quote":review["child_evidence_quote"],
            "contribution_reason":review["contribution_reason"],
        })
    except ValidationError:
        return False
    if not any(finding.parent_evidence_quote.casefold() in parent[key].casefold()
               for key in ("desired_outcome","success_criterion")):
        return False
    if not any(finding.child_evidence_quote.casefold() in child[key].casefold()
               for key in ("desired_outcome","success_criterion")):
        return False
    from .goal_semantic_review import _owner_decision
    return _owner_decision(finding,{
        **proposal,"parent_outcome":parent["desired_outcome"],
        "parent_criterion":parent["success_criterion"],
    })=="ACCEPTED"


def _edge_valid(cur,uid,iid,child,parent):
    p=child["payload"]
    authority=child["creation_authority"]
    if (child["trust_level"]!="TRUSTED_PLATFORM"
        or p.get("authority")!="DELEGATED_PARENT" or p.get("user_approved") is not False
        or p.get("parent_goal_id")!=str(parent["goal_id"])
        or p.get("parent_created_event_id")!=str(parent["created_event_id"])
        or child["source_conversation_id"]!=parent["source_conversation_id"]
        or child["source_turn_id"]!=parent["source_turn_id"]
        or child.get("inherited_admin_approval_id")!=inherited_approval(parent)
        or not delegated_payload_matches(child,p)
        or type(p.get("parent_version")) is not int
        or not 1<=p["parent_version"]<parent["version"]):
        return "GOAL_LINEAGE_INVALID"
    if authority=="DELEGATED_MILESTONE":
        count=weekly_walk_target(child["desired_outcome"],child["success_criterion"])
        target=weekly_walk_target(parent["desired_outcome"],parent["success_criterion"])
        if (child["source_id"]!="goal.delegation.v1"
            or p.get("contribution_kind")!="QUANTITATIVE_WEEKLY_MILESTONE"
            or p.get("method_revision")!="mvp03a1.weekly_walking.1"
            or p.get("source_goal_id")!=str(parent["goal_id"])
            or count is None or target is None or not 1<=count<target
            or p.get("parent_weekly_walks")!=target or p.get("child_weekly_walks")!=count
            or (child["title"],child["desired_outcome"],child["success_criterion"])!=milestone_fields(count)
            or child["horizon"]!="SHORT"):
            return "GOAL_LINEAGE_INVALID"
        return None
    proposal=_proposal_matches(cur,uid,iid,child,parent,p)
    if proposal is None:
        return "GOAL_LINEAGE_UNVERIFIED"
    if authority=="DELEGATED_VERIFIED":
        valid=(child["source_id"] in _COUNT_SOURCE_IDS
            and proposal["decision_method"]=="DETERMINISTIC_COUNT_MILESTONE"
            and p.get("contribution_kind")=="DETERMINISTIC_COUNT_MILESTONE"
            and p.get("method_revision")=="mvp03a2.count.v1"
            and proven_count_milestone(parent["desired_outcome"],parent["success_criterion"],
                                       child["desired_outcome"],child["success_criterion"]))
    elif authority=="DELEGATED_REVIEWED":
        valid=(child["source_id"]=="goal.semantic_review.v1"
            and proposal["decision_method"]=="REVIEW_REQUIRED"
            and p.get("contribution_kind")=="SEMANTIC_REVIEWED"
            and _review_matches(cur,uid,iid,child,parent,p,proposal))
    else:
        valid=False
    if not valid:
        return "GOAL_LINEAGE_UNVERIFIED"
    if not _proposal_sources_current(cur,uid,iid,proposal):
        return "SOURCE_UNVERIFIED"
    return None


def delegated_original_issue(cur,child,parent):
    """Check original delegated proof without consulting a later review."""
    uid,iid=child["user_id"],child["instance_id"]
    event=_event(cur,uid,iid,child["created_event_id"])
    if not _is_event(event,"goal.created.v1","TRUSTED_PLATFORM"):
        return "GOAL_LINEAGE_INVALID"
    p=event["payload"]
    if (p.get("goal_id")!=str(child["goal_id"])
        or not delegated_payload_matches(child,p)
        or p.get("depth")!=child["depth"]
        or child["parent_goal_id"]!=parent["goal_id"]):
        return "GOAL_LINEAGE_INVALID"
    return _edge_valid(cur,uid,iid,{**child,**event},parent)


def goal_alignment(cur,user_id:UUID,instance_id:UUID,goal_id:UUID):
    """Return (decision, reason, exact current Goal version pins).

    At most six ancestors; each non-root edge uses its own stored proof.
    A directly approved child needs a separate current Goal-owned
    contribution review; creation approval alone does not establish it.
    """
    cur.execute(
        """WITH RECURSIVE chain AS (
               SELECT g.*,0 AS distance FROM goal_records g
               WHERE g.user_id=%s AND g.instance_id=%s AND g.goal_id=%s
               UNION ALL
               SELECT g.*,c.distance+1 FROM goal_records g
               JOIN chain c ON g.goal_id=c.parent_goal_id
               WHERE g.user_id=%s AND g.instance_id=%s AND c.distance<%s
           )
           SELECT c.*,e.event_type,e.trust_level,e.source_id,e.payload
           FROM chain c LEFT JOIN events e ON e.event_id=c.created_event_id
             AND e.user_id=c.user_id AND e.instance_id=c.instance_id
           ORDER BY c.distance""",
        (user_id,instance_id,goal_id,user_id,instance_id,_MAX_DEPTH),
    )
    goals=cur.fetchall()
    versions={str(g["goal_id"]):g["version"] for g in goals}
    if (not goals or goals[0]["goal_id"]!=goal_id or len(goals)>_MAX_DEPTH+1
        or goals[-1]["parent_goal_id"] is not None or len(versions)!=len(goals)
        or any(g["depth"]!=len(goals)-i-1 for i,g in enumerate(goals))):
        return "BLOCKED","GOAL_LINEAGE_INVALID",versions
    if any(g["status"]!="ACTIVE" for g in goals):
        return "BLOCKED","GOAL_INACTIVE",versions
    unresolved=False
    for i,goal in enumerate(goals):
        if goal.get("admin_approval_id") is not None:
            from .goal_admin import admin_origin_current
            if not admin_origin_current(cur,goal):
                return "REVIEW","SOURCE_UNVERIFIED",versions
            if i+1<len(goals):
                from .goal_contribution import contribution_review_state
                state,_=contribution_review_state(cur,goal,goals[i+1])
                if state!="CURRENT":
                    unresolved=True
            continue
        if not _is_event(goal,"goal.created.v1",
                         "AUTHENTICATED_USER" if goal["creation_authority"]=="USER_APPROVED"
                         else "TRUSTED_PLATFORM"):
            return "BLOCKED","GOAL_LINEAGE_INVALID",versions
        p=goal["payload"]
        parent=goals[i+1] if i+1<len(goals) else None
        if (p.get("goal_id")!=str(goal["goal_id"])
            or not delegated_payload_matches(goal,p)
            or p.get("parent_goal_id")!=(str(parent["goal_id"]) if parent else None)
            or p.get("depth")!=goal["depth"]):
            return "BLOCKED","GOAL_LINEAGE_INVALID",versions
        if goal["creation_authority"]=="USER_APPROVED":
            approval=_uuid(p.get("approval_turn_id"))
            if p.get("user_approved") is not True or approval is None or approval==goal["source_turn_id"]:
                return "BLOCKED","GOAL_LINEAGE_INVALID",versions
            from .goal_conversation import approved_conversation_origin_current
            if (not source_current(cur,user_id,instance_id,goal["source_conversation_id"],
                                   goal["source_turn_id"],approval)
                or not approved_conversation_origin_current(cur,user_id,instance_id,
                        goal["goal_id"],goal["source_turn_id"],approval)):
                return "REVIEW","SOURCE_UNVERIFIED",versions
            if parent:
                from .goal_contribution import contribution_review_state
                state,_=contribution_review_state(cur,goal,parent)
                if state!="CURRENT":
                    unresolved=True
        elif parent is None:
            return "BLOCKED","GOAL_LINEAGE_INVALID",versions
        else:
            issue=_edge_valid(cur,user_id,instance_id,goal,parent)
            if issue:
                return ("BLOCKED" if issue=="GOAL_LINEAGE_INVALID" else "REVIEW"),issue,versions
            from .goal_contribution import delegated_contribution_state
            state,_=delegated_contribution_state(cur,goal,parent,p)
            if state not in ("CURRENT","DELEGATED_CURRENT"):
                unresolved=True
    if unresolved:
        return "REVIEW","GOAL_LINEAGE_UNVERIFIED",versions
    return "ELIGIBLE","VALIDATED",versions
