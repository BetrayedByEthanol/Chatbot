"""Goal-owned, explicitly reviewed child contribution and delegated reassessment.

An accepted edge supplies the missing relationship proof to ALIGN-01, not a
Task plan, execution grant or parent outcome. Preserve exact source/approval
and bounded material evidence. A sibling creation does not retire other edges.
"""
import hashlib
import json
from datetime import timezone
from uuid import uuid4

from .goal_contracts import ReviewGoalContributionCommand,GoalCommandResult
from .goal_outcome import _locked_lineage,_goal_source_current
from .goal_state import _command,_publish,_version
from .runtime import PermissionDenied,VersionConflict
from .task_state import _graph_read_lock
from .workflow_evidence import lock_scope,require_command_source,source_current,retained_review_current


def _scope(goal):
    return goal["goal_id"],goal["user_id"],goal["instance_id"]


def _signature(goal):
    # Version pins are historical; immutable objective and approved dates
    # are exact, not inferred from a title or a model-generated note.
    fields={k:goal[k] for k in ("title","desired_outcome","success_criterion","horizon")}
    fields["created_event_id"]=str(goal["created_event_id"])
    for k in ("target_at","evaluation_start_at","evaluation_end_at"):
        fields[k]=goal[k].astimezone(timezone.utc).isoformat() if goal[k] else None
    return hashlib.sha256(json.dumps(fields,sort_keys=True,separators=(",",":"),
                                     ensure_ascii=False).encode()).hexdigest()


def _latest(cur,child,parent):
    cur.execute(
        """SELECT * FROM goal_contribution_reviews
           WHERE child_goal_id=%s AND user_id=%s AND instance_id=%s AND parent_goal_id=%s
           ORDER BY review_revision DESC LIMIT 1""",(*_scope(child),parent["goal_id"]))
    return cur.fetchone()


def _payload(row):
    return {
        **{k:str(row[k]) for k in ("review_id","parent_goal_id","child_goal_id",
            "source_conversation_id","source_turn_id","approval_turn_id")},
        **{k:row[k] for k in ("reviewed_parent_version","reviewed_child_version",
            "review_revision","decision","parent_signature","child_signature",
            "parent_quote","child_quote","reason")},
        "previous_review_id":str(row["previous_review_id"]) if row["previous_review_id"] else None,
        "parent_evidence_ids":[str(i) for i in row["parent_evidence_ids"]],
        "goal_changed":False,"parent_outcome_verified":False,"dispatch_authorized":False,
    }


def _quotes_match(row,child,parent):
    return all(isinstance(row[k],str) and bool(row[k].strip())
               and any(row[k].casefold() in goal[field].casefold()
                       for field in ("desired_outcome","success_criterion"))
               for k,goal in (("parent_quote",parent),("child_quote",child)))


def _latest_evidence_id(cur,parent):
    cur.execute(
        """SELECT evidence_id FROM goal_evidence WHERE goal_id=%s AND user_id=%s
           AND instance_id=%s ORDER BY goal_version DESC,evidence_id LIMIT 1""",_scope(parent))
    row=cur.fetchone()
    return row["evidence_id"] if row else None


def _pins_current(cur,parent,ids,*,require_latest=True):
    if len(ids)>3 or len(set(ids))!=len(ids):
        return False
    if require_latest:
        latest=_latest_evidence_id(cur,parent)
        if latest is not None and latest not in ids:
            return False
    if not ids:
        return True
    cur.execute(
        """SELECT g.evidence_id,g.source_conversation_id,g.source_turn_id,
                  e.event_type,e.trust_level,e.payload
           FROM goal_evidence g JOIN events e ON e.event_id=g.event_id
             AND e.user_id=g.user_id AND e.instance_id=g.instance_id
           WHERE g.goal_id=%s AND g.user_id=%s AND g.instance_id=%s AND g.evidence_id=ANY(%s)
             AND goal_report_reference_current(g.user_id,g.instance_id,g.goal_id,g.evidence_id)""",
        (*_scope(parent),list(ids)))
    rows=cur.fetchall()
    return len(rows)==len(ids) and all(
        r["event_type"]=="goal.evidence.recorded.v1" and r["trust_level"]=="AUTHENTICATED_USER"
        and isinstance(r["payload"],dict) and r["payload"].get("evidence_id")==str(r["evidence_id"])
        and r["payload"].get("goal_id")==str(parent["goal_id"])
        and r["payload"].get("source_turn_id")==str(r["source_turn_id"])
        and source_current(cur,parent["user_id"],parent["instance_id"],
                           r["source_conversation_id"],r["source_turn_id"])
        for r in rows)


def _edge_scope_inventory(cur,parent):
    """Bound only the new method-attribution inventory, not Goal-wide history."""
    from .procedure_obstacle_context import MAX_OBSTACLES,_scope as method_scope
    cur.execute(
        """SELECT g.evidence_id,g.goal_version,g.source_conversation_id,g.source_turn_id,
                  e.event_type,e.trust_level,e.payload
           FROM goal_evidence g JOIN events e ON e.event_id=g.event_id
             AND e.user_id=g.user_id AND e.instance_id=g.instance_id
           WHERE g.goal_id=%s AND g.user_id=%s AND g.instance_id=%s
             AND g.evidence_kind='OBSTACLE'
             AND (e.payload ? 'affected_method' OR e.payload ? 'scope_approval_turn_id')
           ORDER BY g.goal_version,g.evidence_id LIMIT %s""",(*_scope(parent),MAX_OBSTACLES+1))
    rows=cur.fetchall()
    if len(rows)>MAX_OBSTACLES:
        return None
    excluded=[]
    unresolved=[]
    for row in rows:
        valid=_pins_current(cur,parent,(row["evidence_id"],),require_latest=False)
        scope,_=method_scope(cur,parent,row,valid)
        if scope=="AFFECTED_METHOD":
            excluded.append(row["evidence_id"])
        else:
            unresolved.append(row["evidence_id"])
    return excluded,unresolved


def _edge_pins_current(cur,parent,ids):
    inventory=_edge_scope_inventory(cur,parent)
    if inventory is None:
        return False
    excluded,unresolved=inventory
    # Loss of previously excluded attribution can make an older report
    # relevant again, even if a newer ordinary report exists.
    if any(eid not in ids for eid in unresolved):
        return False
    cur.execute(
        """SELECT evidence_id FROM goal_evidence WHERE goal_id=%s AND user_id=%s
           AND instance_id=%s AND NOT (evidence_id=ANY(%s::uuid[]))
           ORDER BY goal_version DESC,evidence_id LIMIT 1""",(*_scope(parent),excluded))
    latest=cur.fetchone()
    return (latest is None or latest["evidence_id"] in ids) and _pins_current(
        cur,parent,ids,require_latest=False)


def _material_changed(cur,row,child,parent,*,contextual=True):
    # Parent evidence, reviewed outcome or strategy selection after the
    # review can change the contribution's suitability. Selecting a child
    # strategy is also a material change to how it contributes. Ordinary
    # child progress and sibling admission are not material changes.
    # Terminal status cannot silently revive after reopen.
    scope=_scope(parent)
    version=row["reviewed_parent_version"]
    inventory=_edge_scope_inventory(cur,parent) if contextual else ([],[])
    if inventory is None:
        return True
    excluded,_=inventory
    cur.execute(
        """SELECT (%s AND (
              EXISTS(SELECT 1 FROM goal_evidence WHERE goal_id=%s AND user_id=%s
                   AND instance_id=%s AND goal_version>%s AND NOT (evidence_id=ANY(%s::uuid[])))
           OR EXISTS(SELECT 1 FROM goal_outcome_assessments WHERE goal_id=%s AND user_id=%s
                   AND instance_id=%s AND goal_version>%s)))
           OR EXISTS(SELECT 1 FROM goal_strategy_selections WHERE goal_id=%s AND user_id=%s
                   AND instance_id=%s AND goal_version>%s)
           OR EXISTS(SELECT 1 FROM goal_status_revisions WHERE goal_id=%s AND user_id=%s
                   AND instance_id=%s AND goal_version>%s AND new_status IN ('ACHIEVED','ABANDONED'))
           OR EXISTS(SELECT 1 FROM goal_status_revisions WHERE goal_id=%s AND user_id=%s
                   AND instance_id=%s AND goal_version>%s AND new_status IN ('ACHIEVED','ABANDONED'))
           OR EXISTS(SELECT 1 FROM goal_strategy_selections WHERE goal_id=%s AND user_id=%s
                   AND instance_id=%s AND goal_version>%s)
           AS changed""",
        (contextual,*scope,version,excluded,*scope,version,*scope,version,*scope,version,
         *_scope(child),row["reviewed_child_version"],*_scope(child),row["reviewed_child_version"]))
    return cur.fetchone()["changed"]


def contribution_review_state(cur,child,parent):
    """Read latest explicit edge review under caller's existing fences.

    Never fall back to an older accepted revision after withdrawal/retirement.
    ALIGN independently validates each endpoint's origin and active ancestry.
    """
    if child["parent_goal_id"]!=parent["goal_id"]:
        return "UNREVIEWED",None
    row=_latest(cur,child,parent)
    if row is None:
        return "UNREVIEWED",None
    rid=row["review_id"]
    if not retained_review_current(cur,child["user_id"],child["instance_id"],rid,"goal_contribution"):
        return "REASSESSMENT_REQUIRED",rid
    if (child["version"]<=row["reviewed_child_version"]
        or parent["version"]<row["reviewed_parent_version"]):
        return "REASSESSMENT_REQUIRED",rid
    cur.execute(
        """SELECT event_type,trust_level,payload FROM events
           WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
        (row["event_id"],child["user_id"],child["instance_id"]))
    event=cur.fetchone()
    if (event is None or event["event_type"]!="goal.contribution.reviewed.v1"
        or event["trust_level"]!="AUTHENTICATED_USER" or event["payload"]!=_payload(row)
        or not source_current(cur,child["user_id"],child["instance_id"],
                              row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"])):
        return "REASSESSMENT_REQUIRED",rid
    # A withdrawn retirement is not a current negative coverage decision,
    # but must NEVER restore a historical positive contribution.
    if row["decision"]=="RETIRE":
        return "RETIRED",rid
    if (row["decision"]!="ACCEPT"
        or row["parent_signature"]!=_signature(parent)
        or row["child_signature"]!=_signature(child)
        or not _quotes_match(row,child,parent)
        or _material_changed(cur,row,child,parent)
        or not _edge_pins_current(cur,parent,row["parent_evidence_ids"])):
        return "REASSESSMENT_REQUIRED",rid
    return "CURRENT",rid


def delegated_contribution_state(cur,child,parent,creation):
    """Supplement, never replace, independently verified original delegation.

    Contextual semantic proofs require review after new parent evidence or
    outcome assessments. Numeric proofs retain their deterministic relation
    across ordinary progress. Strategy selections and terminal lifecycle
    revisions are material for both. The latest explicit review controls
    subsequent reassessment; withdrawal never revives the creation proof.
    """
    state,rid=contribution_review_state(cur,child,parent)
    if rid is not None:
        return state,rid
    baseline={"reviewed_parent_version":creation["parent_version"],
              "reviewed_child_version":1}
    if _material_changed(cur,baseline,child,parent,
                         contextual=child["creation_authority"]=="DELEGATED_REVIEWED"):
        return "REASSESSMENT_REQUIRED",None
    return "DELEGATED_CURRENT",None


def review_goal_contribution(connection,actor,command:ReviewGoalContributionCommand):
    """Append explicit acceptance/retirement and advance only child revision."""
    if type(command) is not ReviewGoalContributionCommand:
        raise TypeError("expected validated contribution review")
    def apply(cur,who,cmd,receipt):
        _graph_read_lock(cur,who,cmd.instance_id)
        lineage=_locked_lineage(cur,who,cmd.instance_id,cmd.child_goal_id,write=True)
        child=lineage[0]
        if len(lineage)<2 or lineage[1]["goal_id"]!=cmd.parent_goal_id:
            raise VersionConflict("contribution requires actual direct parent")
        parent=lineage[1]
        _version(child,cmd.expected_child_version)
        _version(parent,cmd.expected_parent_version)
        # A delegated edge may be re-reviewed, but its original creation
        # proof must remain independently valid. No authority conversion.
        prior=_latest(cur,child,parent)
        if (prior["review_id"] if prior else None)!=cmd.expected_previous_review_id:
            raise VersionConflict("contribution review head changed")
        if cmd.decision=="RETIRE" and prior is None:
            raise VersionConflict("no contribution review to retire")
        if cmd.decision=="RETIRE" and prior["decision"]=="RETIRE":
            state,_=contribution_review_state(cur,child,parent)
            if state=="RETIRED":
                raise VersionConflict("contribution already has a current retirement")
        cur.execute(
            """SELECT count(*) AS n FROM conversation_turns
               WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
                 AND turn_id=ANY(%s) AND selection_generation=%s""",
            (who.user_id,cmd.instance_id,cmd.conversation_id,
             [cmd.evidence_turn_id,cmd.approval_turn_id],cmd.expected_generation))
        if cur.fetchone()["n"]!=2:
            raise PermissionDenied("contribution approval generation changed")
        row=dict(review_id=uuid4(),parent_goal_id=cmd.parent_goal_id,child_goal_id=cmd.child_goal_id,
            reviewed_parent_version=parent["version"],reviewed_child_version=child["version"],
            review_revision=prior["review_revision"]+1 if prior else 1,
            previous_review_id=cmd.expected_previous_review_id,decision=cmd.decision,
            parent_signature=_signature(parent),child_signature=_signature(child),
            parent_quote=cmd.parent_quote,child_quote=cmd.child_quote,reason=cmd.reason,
            parent_evidence_ids=list(cmd.parent_evidence_ids),source_conversation_id=cmd.conversation_id,
            source_turn_id=cmd.evidence_turn_id,approval_turn_id=cmd.approval_turn_id)
        if cmd.decision=="ACCEPT" and (child["status"]!="ACTIVE" or not _quotes_match(row,child,parent)):
            raise VersionConflict("contribution requires active child and exact approved objective quotes")
        event=_publish(cur,who,cmd.instance_id,"goal.contribution.reviewed.v1",_payload(row),receipt)
        cur.execute(
            """INSERT INTO goal_contribution_reviews(
                 review_id,user_id,instance_id,parent_goal_id,child_goal_id,
                 reviewed_parent_version,reviewed_child_version,review_revision,previous_review_id,
                 decision,parent_signature,child_signature,parent_quote,child_quote,reason,
                 parent_evidence_ids,source_conversation_id,source_turn_id,approval_turn_id,event_id)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (row["review_id"],who.user_id,cmd.instance_id,cmd.parent_goal_id,cmd.child_goal_id,
             row["reviewed_parent_version"],row["reviewed_child_version"],row["review_revision"],
             row["previous_review_id"],row["decision"],row["parent_signature"],row["child_signature"],
             row["parent_quote"],row["child_quote"],row["reason"],row["parent_evidence_ids"],
             row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"],event))
        version=child["version"]+1
        cur.execute(
            """UPDATE goal_records SET version=%s,updated_at=clock_timestamp()
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s""",(version,*_scope(child)))
        # Late Memory fence after all owner writes and FK locks. No new
        # domain locks or model calls follow. Retirement remains possible
        # even if the historical positive proof is now stale.
        lock_scope(cur,who.user_id,cmd.instance_id)
        require_command_source(cur,who,cmd)
        if cmd.decision=="ACCEPT":
            from .goal_alignment import goal_alignment,delegated_original_issue
            decision,_,_=goal_alignment(cur,who.user_id,cmd.instance_id,parent["goal_id"])
            origin_current=(_goal_source_current(cur,child) if child["creation_authority"]=="USER_APPROVED"
                            else delegated_original_issue(cur,child,parent) is None)
            if (decision!="ELIGIBLE" or not origin_current
                or not _edge_pins_current(cur,parent,row["parent_evidence_ids"])):
                raise VersionConflict("contribution evidence requires reassessment")
            state,_=contribution_review_state(cur,{**child,"version":version},parent)
            if state!="CURRENT":
                raise VersionConflict("contribution proof changed before commit")
        else:
            state,_=contribution_review_state(cur,{**child,"version":version},parent)
            if state!="RETIRED":
                raise VersionConflict("contribution retirement proof changed before commit")
        return GoalCommandResult(goal_id=cmd.child_goal_id,goal_version=version,
            event_id=event,action="GOAL_CONTRIBUTION_REVIEWED",entity_id=row["review_id"])
    return _command(connection,actor,command,"goal.contribution.review.v1",apply)
