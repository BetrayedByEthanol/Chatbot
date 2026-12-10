"""Goal-owned, explicit conflict assessments and pairwise priority preferences.

Conflict reports are not inferred from text, dates, or strategy scores.
Only a source-current, explicitly approved resource preference can influence
the bounded Background producer and contested P0 claim ordering. Nothing here changes Task/Goal status or
provides permission, exclusivity, suspension, or a scheduler claim.
"""
from datetime import datetime
from uuid import UUID,NAMESPACE_URL,uuid5

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_contracts import (
    SetGoalArbitrationCommand,GoalArbitrationView,GoalArbitrationList,GoalCommandResult,
)
from .goal_relationships import _graph_lock,_root
from .goal_relationship_contracts import dependency_graph_valid
from .goal_outcome import _goal_source_current
from .goal_state import _command,_goal,_publish,_read_selected,_version
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict
from .task_state import _graph_read_lock
from .workflow_evidence import lock_scope,require_command_source,source_current

MAX_OPEN=128


def _open_rows(cur,uid,iid):
    cur.execute(
        """SELECT * FROM goal_arbitrations WHERE user_id=%s AND instance_id=%s
           AND decision<>'RESOLVED' ORDER BY arbitration_id LIMIT %s""",
        (uid,iid,MAX_OPEN+1))
    rows=cur.fetchall()
    if len(rows)>MAX_OPEN:
        raise VersionConflict("Goal arbitration exceeds bounded open record budget")
    return rows


def _ordering_rows(cur,uid,iid,rows,*,pairs=()):
    """Include exact resolved non-resource heads for ordering-relevant pairs.

    Pair/kind uniqueness bounds extra history to three heads per pair.
    The open-record budget remains structural; caller holds graph fence.
    """
    pairs=sorted({tuple(sorted(pair)) for pair in pairs if pair[0]!=pair[1]}
                 |{(row["goal_id"],row["other_goal_id"]) for row in rows})
    if not pairs:
        return list(rows)
    left,right=zip(*pairs)
    cur.execute(
        """SELECT a.* FROM unnest(%s::uuid[],%s::uuid[]) AS pair(left_id,right_id)
           JOIN goal_arbitrations a ON a.goal_id=pair.left_id
             AND a.other_goal_id=pair.right_id
           WHERE a.user_id=%s AND a.instance_id=%s
             AND a.decision='RESOLVED' AND a.conflict_kind<>'RESOURCE'
           ORDER BY a.arbitration_id""",
        (list(left),list(right),uid,iid))
    return list(rows)+cur.fetchall()


def _blocks_pair_preference(view):
    # Recorded resolution is historical, not proof of current resolution.
    return view.conflict_kind!="RESOURCE" and view.clarification_required


def _edge(row):
    preferred=row["preferred_goal_id"]
    other=row["other_goal_id"] if preferred==row["goal_id"] else row["goal_id"]
    return preferred,other


def set_goal_arbitration(connection:Connection,actor:TrustedActor,
                         command:SetGoalArbitrationCommand)->GoalCommandResult:
    if type(command) is not SetGoalArbitrationCommand:
        raise TypeError("expected validated Goal arbitration command")

    return _command(connection,actor,command,"goal.arbitration.set.v1",_apply_arbitration)


def _apply_arbitration(cur,who,cmd,receipt,*,admin_approval=None):
    """Shared Goal owner transaction; admin caller has already fenced exact approval."""
    uid,iid=who.user_id,cmd.instance_id
    _graph_lock(cur,who,iid)
    left,right=sorted((cmd.goal_id,cmd.other_goal_id))
    goals={gid:_goal(cur,who,iid,gid) for gid in (left,right)}
    _version(goals[cmd.goal_id],cmd.expected_goal_version)
    _version(goals[cmd.other_goal_id],cmd.expected_other_goal_version)
    if not all(_root(g) for g in goals.values()):
        raise VersionConflict("arbitration requires independently approved root Goals")
    if cmd.decision!="RESOLVED" and any(g["status"] not in ("ACTIVE","PAUSED") for g in goals.values()):
        raise VersionConflict("arbitration requires ongoing Goals")
    if admin_approval is None:
        cur.execute(
            """SELECT count(*) AS n FROM conversation_turns
               WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
                 AND turn_id=ANY(%s) AND selection_generation=%s""",
            (uid,iid,cmd.conversation_id,[cmd.evidence_turn_id,cmd.approval_turn_id],
             cmd.expected_generation))
        if cur.fetchone()["n"]!=2:
            raise PermissionDenied("arbitration approval generation changed")
    aid=uuid5(NAMESPACE_URL,f"persona-agent/goal-arbitration/{uid}/{iid}/{left}/{right}/{cmd.conflict_kind}")
    cur.execute(
        """SELECT * FROM goal_arbitrations WHERE arbitration_id=%s
           AND user_id=%s AND instance_id=%s FOR UPDATE""",(aid,uid,iid))
    prior=cur.fetchone()
    revision=prior["revision"] if prior else 0
    if revision!=cmd.expected_revision:
        raise VersionConflict("Goal arbitration revision changed")
    cur.execute("SELECT clock_timestamp() AS now")
    now=cur.fetchone()["now"]
    if cmd.expires_at is not None and cmd.expires_at<=now:
        raise VersionConflict("preference expiry must be in the future")
    if cmd.decision!="RESOLVED":
        rows=_open_rows(cur,uid,iid)
        remaining=[r for r in rows if r["arbitration_id"]!=aid]
        if len(remaining)>=MAX_OPEN:
            raise VersionConflict("open Goal arbitration budget exhausted")
        # Structural cycles remain invalid even if a preference source
        # has been withdrawn; explicitly resolve/revise an old edge.
        edges=[_edge(r) for r in remaining if r["decision"]=="PREFER"]
        if cmd.decision=="PREFER":
            edges.append((cmd.preferred_goal_id,
                          right if cmd.preferred_goal_id==left else left))
        if not dependency_graph_valid(edges):
            raise VersionConflict("Goal resource preference cycle")
    payload=dict(arbitration_id=str(aid),goal_id=str(left),other_goal_id=str(right),
        conflict_kind=cmd.conflict_kind,decision=cmd.decision,
        preferred_goal_id=str(cmd.preferred_goal_id) if cmd.preferred_goal_id else None,
        expires_at=cmd.expires_at.isoformat() if cmd.expires_at else None,
        revision=revision+1,goal_version=goals[left]["version"],other_goal_version=goals[right]["version"],
        **(dict(source_conversation_id=str(cmd.conversation_id),source_turn_id=str(cmd.evidence_turn_id),
                approval_turn_id=str(cmd.approval_turn_id)) if admin_approval is None else
           dict(admin_approval_id=str(receipt),approval_sha256=admin_approval["approval_sha256"],
                approval_source="AUTHENTICATED_APPLICATION")),
        previous_event_id=str(prior["event_id"]) if prior else None,
        exclusive=False,dispatch_authorized=False)
    event=_publish(cur,who,iid,"goal.arbitration.recorded.v1",payload,receipt)
    cur.execute(
        """INSERT INTO goal_arbitrations(arbitration_id,user_id,instance_id,goal_id,other_goal_id,
               conflict_kind,decision,preferred_goal_id,expires_at,revision,goal_version,other_goal_version,
               source_conversation_id,source_turn_id,approval_turn_id,event_id,admin_approval_id)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT(arbitration_id) DO UPDATE SET
               decision=excluded.decision,preferred_goal_id=excluded.preferred_goal_id,
               expires_at=excluded.expires_at,revision=excluded.revision,
               goal_version=excluded.goal_version,other_goal_version=excluded.other_goal_version,
               source_conversation_id=excluded.source_conversation_id,
               source_turn_id=excluded.source_turn_id,approval_turn_id=excluded.approval_turn_id,
               event_id=excluded.event_id,admin_approval_id=excluded.admin_approval_id,
               updated_at=clock_timestamp()""",
        (aid,uid,iid,left,right,cmd.conflict_kind,cmd.decision,cmd.preferred_goal_id,cmd.expires_at,
         revision+1,goals[left]["version"],goals[right]["version"],
         cmd.conversation_id if admin_approval is None else None,
         cmd.evidence_turn_id if admin_approval is None else None,
         cmd.approval_turn_id if admin_approval is None else None,event,
         receipt if admin_approval is not None else None))
    lock_scope(cur,uid,iid)
    if admin_approval is None:
        require_command_source(cur,who,cmd)
    if cmd.decision!="RESOLVED" and not all(_goal_source_current(cur,g) for g in goals.values()):
        raise VersionConflict("Goal origin requires reassessment")
    return GoalCommandResult(goal_id=cmd.goal_id,goal_version=goals[cmd.goal_id]["version"],
        event_id=event,entity_id=aid,action="GOAL_ARBITRATION_RECORDED")


def _proof_current(cur,row):
    cur.execute(
        """SELECT event_type,trust_level,source_id,payload FROM events
           WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
        (row["event_id"],row["user_id"],row["instance_id"]))
    ev=cur.fetchone()
    if not ev or ev["event_type"]!="goal.arbitration.recorded.v1" or ev["trust_level"]!="AUTHENTICATED_USER":
        return False
    p=ev["payload"]
    if row.get("admin_approval_id") is not None:
        from .goal_admin import admin_arbitration_current
        return admin_arbitration_current(cur,row,ev)
    if not isinstance(p,dict):
        return False
    expected={k:str(row[k]) for k in ("arbitration_id","goal_id","other_goal_id",
        "source_conversation_id","source_turn_id","approval_turn_id")}
    expected.update(conflict_kind=row["conflict_kind"],decision=row["decision"],revision=row["revision"],
        goal_version=row["goal_version"],other_goal_version=row["other_goal_version"],
        preferred_goal_id=str(row["preferred_goal_id"]) if row["preferred_goal_id"] else None,
        exclusive=False,dispatch_authorized=False)
    if not all(p.get(k)==v for k,v in expected.items()):
        return False
    try:
        expiry=datetime.fromisoformat(p["expires_at"]) if p.get("expires_at") else None
    except (ValueError,TypeError):
        return False
    return expiry==row["expires_at"] and source_current(cur,row["user_id"],row["instance_id"],
        row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"])


def _completed_since(cur,row):
    # Completion/abandonment retires a preference even if a Goal is later
    # reopened. A pause is temporary and does not erase it.
    cur.execute(
        """SELECT 1 FROM goal_status_revisions
           WHERE user_id=%s AND instance_id=%s AND new_status IN ('ACHIEVED','ABANDONED')
             AND ((goal_id=%s AND goal_version>%s) OR (goal_id=%s AND goal_version>%s))
           LIMIT 1""",(row["user_id"],row["instance_id"],row["goal_id"],row["goal_version"],
                       row["other_goal_id"],row["other_goal_version"]))
    return cur.fetchone() is not None


def _timed_roots(cur,actor,instance_id,rows):
    """Identify explicit Task deadlines under the relevant roots, not infer slack.

    Caller owns the Task graph read fence. Depth decreases along immutable
    ancestry; historical terminal/suspended Tasks are not time commitments.
    """
    ids=sorted({gid for row in rows if row["decision"]=="PREFER"
                for gid in (row["goal_id"],row["other_goal_id"])})
    if not ids:
        return set()
    cur.execute(
        """WITH RECURSIVE ancestry AS (
               SELECT DISTINCT g.goal_id,g.parent_goal_id,g.depth
               FROM goal_tasks t JOIN goal_records g
                 ON g.goal_id=t.goal_id AND g.user_id=t.user_id AND g.instance_id=t.instance_id
               WHERE t.user_id=%s AND t.instance_id=%s
                 AND t.status='PLANNED' AND NOT t.suspended AND t.deadline IS NOT NULL
                 AND g.status='ACTIVE'
               UNION
               SELECT g.goal_id,g.parent_goal_id,g.depth FROM goal_records g
               JOIN ancestry a ON a.parent_goal_id=g.goal_id AND g.depth=a.depth-1
               WHERE g.user_id=%s AND g.instance_id=%s AND g.status='ACTIVE'
           )
           SELECT goal_id FROM ancestry WHERE parent_goal_id IS NULL AND goal_id=ANY(%s)""",
        (actor.user_id,instance_id,actor.user_id,instance_id,ids))
    return {row["goal_id"] for row in cur.fetchall()}


def _project_rows(cur,actor,instance_id,rows,*,locked_goals=None):
    if not rows:
        return ()
    # Claim arbitration already acquired the combined dependency/root
    # lock union before resource locks. Never acquire new Goal locks here.
    ids=sorted({gid for row in rows for gid in (row["goal_id"],row["other_goal_id"])})
    goals=({gid:_goal(cur,actor,instance_id,gid,lock="SHARE") for gid in ids}
           if locked_goals is None else {gid:locked_goals[gid] for gid in ids})
    lock_scope(cur,actor.user_id,instance_id)
    cur.execute("SELECT clock_timestamp() AS now")
    now=cur.fetchone()["now"]
    origins={gid:_root(g) and _goal_source_current(cur,g) for gid,g in goals.items()}
    timed=_timed_roots(cur,actor,instance_id,rows)
    projected=[]
    for row in rows:
        left,right=row["goal_id"],row["other_goal_id"]
        endpoints=(goals[left],goals[right])
        if not _proof_current(cur,row) or not all(origins[g] for g in (left,right)):
            state="REASSESSMENT_REQUIRED"
        elif row["decision"]=="RESOLVED":
            state="RESOLVED"
        elif _completed_since(cur,row) or any(g["status"]!="ACTIVE" for g in endpoints):
            state="INACTIVE"
        elif row["expires_at"] is not None and row["expires_at"]<=now:
            state="EXPIRED"
        elif row["decision"]=="REVIEW_REQUIRED":
            state="REVIEW_REQUIRED"
        elif (left in timed or right in timed
              or any(g["target_at"] is not None or g["evaluation_end_at"] is not None for g in endpoints)):
            # A date alone is not proof of actual contention or slack.
            # Do not silently let the preference override a time commitment.
            state="DEADLINE_REVIEW"
        else:
            state="PREFERENCE_CURRENT"
        projected.append(GoalArbitrationView(
            arbitration_id=row["arbitration_id"],goal_id=left,other_goal_id=right,
            goal_version=goals[left]["version"],other_goal_version=goals[right]["version"],
            conflict_kind=row["conflict_kind"],recorded_decision=row["decision"],
            revision=row["revision"],state=state,
            preferred_goal_id=row["preferred_goal_id"] if state=="PREFERENCE_CURRENT" else None,
            expires_at=row["expires_at"],event_id=row["event_id"],
            clarification_required=state in ("REVIEW_REQUIRED","REASSESSMENT_REQUIRED","DEADLINE_REVIEW")))
    # An explicit unresolved outcome/deadline/authority issue on the same
    # pair takes precedence over a resource-only ranking recommendation.
    unresolved={(v.goal_id,v.other_goal_id) for v in projected
        if _blocks_pair_preference(v)}
    return tuple(v.model_copy(update={"state":"CONFLICT_REVIEW","preferred_goal_id":None,
                 "clarification_required":True})
        if v.state=="PREFERENCE_CURRENT" and (v.goal_id,v.other_goal_id) in unresolved else v
        for v in projected)


def read_goal_arbitrations(connection:Connection,actor:TrustedActor,instance_id:UUID,
                           *,resolved_limit:int=16)->GoalArbitrationList:
    require_idle(connection)
    _require_actor(actor)
    if not 0<=resolved_limit<=64:
        raise ValueError("invalid resolved history bound")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        return _read_arbitrations(cur,actor,instance_id,resolved_limit=resolved_limit)


def _read_arbitrations(cur,actor,instance_id,*,resolved_limit):
    _graph_read_lock(cur,actor,instance_id)
    _graph_lock(cur,actor,instance_id,read=True)
    rows=_open_rows(cur,actor.user_id,instance_id)
    cur.execute(
        """SELECT * FROM goal_arbitrations WHERE user_id=%s AND instance_id=%s
           AND decision='RESOLVED' ORDER BY updated_at DESC,arbitration_id LIMIT %s""",
        (actor.user_id,instance_id,resolved_limit+1))
    resolved=cur.fetchall()
    # History pagination controls display, never effective ordering.
    visible=list(rows)+resolved[:resolved_limit]
    effective={row["arbitration_id"]:row for row in
        _ordering_rows(cur,actor.user_id,instance_id,rows)+visible}
    views={v.arbitration_id:v for v in
        _project_rows(cur,actor,instance_id,list(effective.values()))}
    return GoalArbitrationList(
        entries=tuple(views[row["arbitration_id"]] for row in visible),
        truncated=len(resolved)>resolved_limit)


def background_resource_preferences(cur,user_id,instance_id):
    """Advisory producer ordering; no new authority or global resource rank.

    Caller owns selected Background/epoch. Same Goal graph fence as owner
    edits, then sorted root rows and Memory. Never take Operation locks.
    """
    actor=TrustedActor(user_id=user_id,source_id="background.goal-arbitration")
    # Most personas have no open arbitration; preserve the existing cheap
    # producer path. A new Goal decision requires Foreground authority.
    cur.execute(
        """SELECT 1 FROM goal_arbitrations WHERE user_id=%s AND instance_id=%s
           AND decision<>'RESOLVED' LIMIT 1""",(user_id,instance_id))
    if cur.fetchone() is None:
        return [],[]
    _graph_read_lock(cur,actor,instance_id)
    _graph_lock(cur,actor,instance_id,read=True)
    rows=_open_rows(cur,user_id,instance_id)
    rows=_ordering_rows(cur,user_id,instance_id,rows)
    views=_project_rows(cur,actor,instance_id,rows)
    preferred,other=[],[]
    for v in views:
        if v.state=="PREFERENCE_CURRENT":
            preferred.append(v.preferred_goal_id)
            other.append(v.other_goal_id if v.preferred_goal_id==v.goal_id else v.goal_id)
    return preferred,other
