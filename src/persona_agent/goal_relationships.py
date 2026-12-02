"""Goal-owned root relationships: authorization, CAS, DAG and provenance.

This graph records explicit links. New Task/closure admission revalidates
their transitive readiness through the Goal owner. A link itself never
schedules, cancels, completes or authorizes work, nor alters approved outcomes.
"""
import hashlib
from uuid import UUID,NAMESPACE_URL,uuid5

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_contracts import SetGoalRelationshipCommand,GoalCommandResult,GoalRelationshipView
from .goal_relationship_contracts import (
    MAX_ACTIVE_RELATIONSHIPS,relationship_endpoints,dependency_graph_valid,
)
from .goal_state import _command,_goal,_publish,_read_selected,_version
from .goal_outcome import _goal_source_current
from .operation_contracts import require_idle
from .runtime import VersionConflict
from .workflow_evidence import lock_scope,require_command_source,source_current


def _graph_lock(cur,actor,instance_id,*,read=False):
    """Serialize relationship edits, including disjoint-endpoint cycle races."""
    function="pg_advisory_xact_lock_shared" if read else "pg_advisory_xact_lock"
    cur.execute(f"SELECT {function}(hashtextextended(%s,0))",
                (f"p3-goal-relationships:{actor.user_id}:{instance_id}",))


def _active_edges(cur,uid,iid):
    cur.execute(
        """SELECT * FROM goal_relationships WHERE user_id=%s AND instance_id=%s
             AND status='ACTIVE' ORDER BY relationship_id LIMIT %s""",
        (uid,iid,MAX_ACTIVE_RELATIONSHIPS+1))
    return list(cur.fetchall())


def _root(goal):
    return (goal["parent_goal_id"] is None and goal["depth"]==0
            and goal["creation_authority"]=="USER_APPROVED")


def set_goal_relationship(connection:Connection,actor:TrustedActor,
                          command:SetGoalRelationshipCommand)->GoalCommandResult:
    if type(command) is not SetGoalRelationshipCommand:
        raise TypeError("expected Goal relationship contract")

    def apply(cur,who,cmd,receipt):
        uid,iid=who.user_id,cmd.instance_id
        _graph_lock(cur,who,iid)
        # Match the existing multi-goal ancestry lock order. No Task graph
        # or Operation locks are acquired here, nor is inference performed.
        endpoints=(cmd.goal_id,cmd.other_goal_id)
        goals={gid:_goal(cur,who,iid,gid) for gid in sorted(endpoints)}
        _version(goals[cmd.goal_id],cmd.expected_goal_version)
        _version(goals[cmd.other_goal_id],cmd.expected_other_goal_version)
        if not all(_root(g) for g in goals.values()):
            raise VersionConflict("relationship requires independently approved root Goals")
        left,right=relationship_endpoints(cmd.relationship_kind,*endpoints)
        relationship_id=uuid5(NAMESPACE_URL,
            f"persona-agent/goal-relationship/{uid}/{iid}/{cmd.relationship_kind}/{left}/{right}")
        cur.execute(
            """SELECT * FROM goal_relationships WHERE relationship_id=%s
                 AND user_id=%s AND instance_id=%s FOR UPDATE""",(relationship_id,uid,iid))
        prior=cur.fetchone()
        old_version=prior["version"] if prior else 0
        if old_version!=cmd.expected_relationship_version:
            raise VersionConflict("Goal relationship revision changed")
        adding=cmd.action=="ADD"
        if adding:
            if prior is not None and prior["status"]=="ACTIVE":
                raise VersionConflict("Goal relationship already active")
            if any(g["status"]=="ABANDONED" for g in goals.values()):
                raise VersionConflict("abandoned Goal cannot acquire a new relationship")
            if (cmd.relationship_kind=="DEPENDS_ON"
                    and goals[left]["status"] not in ("ACTIVE","PAUSED")):
                raise VersionConflict("completed Goal cannot acquire a new prerequisite")
            if not all(_goal_source_current(cur,g) for g in goals.values()):
                raise VersionConflict("Goal origin requires reassessment")
            edges=_active_edges(cur,uid,iid)
            if len(edges)>=MAX_ACTIVE_RELATIONSHIPS:
                raise VersionConflict("active Goal relationship budget exhausted")
            directed=[(e["goal_id"],e["other_goal_id"]) for e in edges
                      if e["relationship_kind"]=="DEPENDS_ON"]
            if cmd.relationship_kind=="DEPENDS_ON":
                directed.append((left,right))
            if not dependency_graph_valid(directed):
                raise VersionConflict("Goal dependency cycle")
        elif prior is None or prior["status"]!="ACTIVE":
            raise VersionConflict("Goal relationship is not active")

        version=old_version+1
        new_status="ACTIVE" if adding else "REMOVED"
        event=_publish(cur,who,iid,"goal.relationship.changed.v1",{
            "relationship_id":str(relationship_id),"relationship_kind":cmd.relationship_kind,
            "goal_id":str(left),"other_goal_id":str(right),"version":version,
            "previous_event_id":str(prior["event_id"]) if prior else None,
            "old_status":prior["status"] if prior else None,"new_status":new_status,
            "goal_version":goals[left]["version"]+1,
            "other_goal_version":goals[right]["version"]+1,
            "source_conversation_id":str(cmd.conversation_id),
            "source_turn_id":str(cmd.evidence_turn_id),
            "source_quote_sha256":hashlib.sha256(cmd.evidence_quote.encode("utf-8")).hexdigest(),
            "approval_turn_id":str(cmd.approval_turn_id),"dispatch_authorized":False,
        },receipt)
        if prior is None:
            cur.execute(
                """INSERT INTO goal_relationships(relationship_id,user_id,instance_id,goal_id,
                       other_goal_id,relationship_kind,status,version,source_conversation_id,
                       source_turn_id,source_quote,approval_turn_id,event_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (relationship_id,uid,iid,left,right,cmd.relationship_kind,new_status,version,
                 cmd.conversation_id,cmd.evidence_turn_id,cmd.evidence_quote,cmd.approval_turn_id,event))
        else:
            cur.execute(
                """UPDATE goal_relationships SET status=%s,version=%s,source_conversation_id=%s,
                       source_turn_id=%s,source_quote=%s,approval_turn_id=%s,event_id=%s,
                       updated_at=clock_timestamp()
                   WHERE relationship_id=%s AND user_id=%s AND instance_id=%s""",
                (new_status,version,cmd.conversation_id,cmd.evidence_turn_id,cmd.evidence_quote,
                 cmd.approval_turn_id,event,relationship_id,uid,iid))
        # Relationship edits invalidate old endpoint version pins, not Goal
        # outcomes, status, strategy, task, or completion evidence.
        cur.execute(
            """UPDATE goal_records SET version=version+1,updated_at=clock_timestamp()
               WHERE user_id=%s AND instance_id=%s AND goal_id=ANY(%s::uuid[])""",
            (uid,iid,list(endpoints)))
        lock_scope(cur,uid,iid)
        require_command_source(cur,who,cmd)
        if adding and not all(_goal_source_current(cur,g) for g in goals.values()):
            raise VersionConflict("Goal origin changed during relationship admission")
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=cmd.expected_goal_version+1,
            event_id=event,entity_id=relationship_id,
            action="RELATIONSHIP_ADDED" if adding else "RELATIONSHIP_REMOVED")
    return _command(connection,actor,command,"goal.relationship.set.v1",apply)


def _relationship_source_current(cur,row):
    cur.execute(
        """SELECT event_type,trust_level,payload FROM events
           WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
        (row["event_id"],row["user_id"],row["instance_id"]))
    event=cur.fetchone()
    if (event is None or event["event_type"]!="goal.relationship.changed.v1"
        or event["trust_level"]!="AUTHENTICATED_USER"):
        return False
    payload=event["payload"]
    expected={key:str(row[key]) for key in ("relationship_id","goal_id","other_goal_id",
        "relationship_kind","source_conversation_id","source_turn_id","approval_turn_id")}
    expected.update(version=row["version"],new_status=row["status"],dispatch_authorized=False,
        source_quote_sha256=hashlib.sha256(row["source_quote"].encode("utf-8")).hexdigest())
    return (all(payload.get(k)==v for k,v in expected.items())
        and source_current(cur,row["user_id"],row["instance_id"],row["source_conversation_id"],
                           row["source_turn_id"],row["approval_turn_id"]))


def _project(cur,rows,goals):
    active_ids={gid for row in rows if row["status"]=="ACTIVE"
                for gid in (row["goal_id"],row["other_goal_id"])}
    valid={gid:_root(goals[gid]) and _goal_source_current(cur,goals[gid])
           and goals[gid]["status"]!="ABANDONED" for gid in active_ids}
    result=[]
    for row in rows:
        left,right=row["goal_id"],row["other_goal_id"]
        eligible=(row["status"]=="REMOVED" or (valid[left] and valid[right]))
        eligible=eligible and _relationship_source_current(cur,row)
        result.append(GoalRelationshipView(
            relationship_id=row["relationship_id"],goal_id=left,other_goal_id=right,
            relationship_kind=row["relationship_kind"],status=row["status"],version=row["version"],
            goal_version=goals[left]["version"],other_goal_version=goals[right]["version"],
            source_conversation_id=row["source_conversation_id"],source_turn_id=row["source_turn_id"],
            approval_turn_id=row["approval_turn_id"],event_id=row["event_id"],
            evidence_status="CURRENT" if eligible else "REASSESSMENT_REQUIRED"))
    return tuple(result)


def list_goal_relationships(connection:Connection,actor:TrustedActor,
                            instance_id:UUID)->tuple[GoalRelationshipView,...]:
    """Bounded current planning graph; never infer dependency satisfaction."""
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        _graph_lock(cur,actor,instance_id,read=True)
        rows=_active_edges(cur,actor.user_id,instance_id)
        if len(rows)>MAX_ACTIVE_RELATIONSHIPS:
            raise VersionConflict("Goal relationship graph exceeds bounded read")
        ids=sorted({gid for row in rows for gid in (row["goal_id"],row["other_goal_id"])})
        goals={gid:_goal(cur,actor,instance_id,gid,lock="SHARE") for gid in ids}
        lock_scope(cur,actor.user_id,instance_id)
        return _project(cur,rows,goals)


def read_goal_relationship(connection:Connection,actor:TrustedActor,instance_id:UUID,
                           relationship_id:UUID)->GoalRelationshipView|None:
    """Exact scoped identity read, including a retired edge's CAS revision."""
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        _graph_lock(cur,actor,instance_id,read=True)
        cur.execute(
            """SELECT * FROM goal_relationships WHERE relationship_id=%s
                 AND user_id=%s AND instance_id=%s""",
            (relationship_id,actor.user_id,instance_id))
        row=cur.fetchone()
        if row is None:
            return None
        goals={gid:_goal(cur,actor,instance_id,gid,lock="SHARE")
               for gid in sorted((row["goal_id"],row["other_goal_id"]))}
        lock_scope(cur,actor.user_id,instance_id)
        return _project(cur,[row],goals)[0]
