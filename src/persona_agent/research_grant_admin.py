"""Goal-owned exact research/synthesis grant withdrawal and scoped metadata."""
from .contracts import TrustedActor
from .runtime import PermissionDenied,VersionConflict
from .external_research_contracts import RESEARCH_OPERATION,SYNTHESIS_OPERATION

_TYPES={
    "RESEARCH_GRANT":("external_strategy_research","research_id",RESEARCH_OPERATION),
    "SYNTHESIS_GRANT":("research_synthesis_jobs","synthesis_id",SYNTHESIS_OPERATION),
}


def require_grant_active(cur,user_id,instance_id,kind,target_id):
    """Call after locking the immutable stage FOR SHARE.

    Separate statement observes withdrawal committed while waiting for the
    stage lock under the normal READ COMMITTED owner path.
    """
    cur.execute("""SELECT 1 FROM research_admin_grant_withdrawals
                   WHERE user_id=%s AND instance_id=%s AND kind=%s AND target_id=%s""",
                (user_id,instance_id,kind,target_id))
    if cur.fetchone() is not None:
        raise PermissionDenied("individual research grant withdrawn")


def _projection(kind):
    table,key,operation_type=_TYPES[kind]
    # Interpolated identifiers and literals are fixed module constants.
    return f"""SELECT '{kind}' AS kind,j.{key} AS target_id,j.goal_id,j.selection_generation,
                  CASE WHEN w.event_id IS NOT NULL THEN 'INVALIDATED'
                       WHEN o.status='COMPLETED' THEN 'COMPLETED' ELSE 'AUTHORIZED' END AS status,
                  CASE WHEN w.event_id IS NOT NULL OR o.status='COMPLETED' THEN 2 ELSE 1 END AS version,
                  o.status AS operation_status,w.request_id AS withdrawal_request_id
               FROM {table} j
               LEFT JOIN operations o ON o.operation_id=j.{key}
                   AND o.user_id=j.user_id AND o.instance_id=j.instance_id
                   AND o.operation_type='{operation_type}'
               LEFT JOIN research_admin_grant_withdrawals w ON w.user_id=j.user_id
                   AND w.instance_id=j.instance_id AND w.target_id=j.{key} AND w.kind='{kind}'
               WHERE j.user_id=%s AND j.instance_id=%s"""


def research_grant_target(cur,user_id,instance_id,kind,target_id):
    _,key,_=_TYPES[kind]
    cur.execute(_projection(kind)+f" AND j.{key}=%s",(user_id,instance_id,target_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("research grant unavailable")
    return row


def list_research_grants(cur,user_id,instance_id,limit,after):
    scope=(user_id,instance_id)
    cur.execute("SELECT * FROM ("+_projection("RESEARCH_GRANT")+" UNION ALL "+
                _projection("SYNTHESIS_GRANT")+""") g WHERE status='AUTHORIZED'
                AND (%s::text IS NULL OR (kind,target_id)>(%s::text,%s::uuid))
                ORDER BY kind,target_id LIMIT %s""",
                (*scope,*scope,after.kind if after else None,
                 after.kind if after else None,after.target_id if after else None,limit+1))
    return cur.fetchall()


def withdraw_research_grant(cur,actor,instance_id,kind,target_id,expected_version,request_id,audit):
    """Called under authenticated selected-session fence and exact approval."""
    if type(actor) is not TrustedActor or actor.application_session_id is None:
        raise PermissionDenied("research grant withdrawal requires application authority")
    table,key,_=_TYPES[kind]
    cur.execute(f"""SELECT goal_id FROM {table} WHERE user_id=%s AND instance_id=%s
                    AND {key}=%s FOR UPDATE""",(actor.user_id,instance_id,target_id))
    stage=cur.fetchone()
    if stage is None:
        raise PermissionDenied("research grant unavailable")
    if expected_version!=1:
        raise VersionConflict("research grant version changed")
    target=research_grant_target(cur,actor.user_id,instance_id,kind,target_id)
    if target["status"]!="AUTHORIZED":
        raise VersionConflict("research grant already resolved or completed")
    # Do not lock Operation after stage; P0 may hold Operation first.
    from .goal_state import _publish
    event=_publish(cur,actor,instance_id,"goal.research.grant_withdrawn.v1",{
        "kind":kind,"target_id":str(target_id),"goal_id":str(stage["goal_id"]),
        "previous_version":1,"new_version":2,**audit},request_id)
    cur.execute("""INSERT INTO research_admin_grant_withdrawals(
                   user_id,instance_id,kind,target_id,research_id,synthesis_id,request_id,event_id)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                (actor.user_id,instance_id,kind,target_id,
                 target_id if kind=="RESEARCH_GRANT" else None,
                 target_id if kind=="SYNTHESIS_GRANT" else None,request_id,event))
    return "INVALIDATED",event,2
