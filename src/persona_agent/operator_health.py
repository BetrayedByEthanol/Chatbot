"""Trusted local scoped health snapshot, including inactive instances."""
from psycopg.rows import dict_row
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operational_admin import _OPERATION_COLUMNS,_public

def read_operator_health(connection,authority,*,limit=50):
    require_idle(connection)
    _authority(authority)
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("invalid health limit")
    uid,iid=authority.user_id,authority.instance_id
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL statement_timeout='5s'")
        _scope(cur,uid,iid)
        cur.execute("""SELECT mode,generation FROM persona_selection WHERE user_id=%s AND instance_id=%s""",(uid,iid))
        selection=cur.fetchone()
        cur.execute("""SELECT status,count(*) AS count FROM operations
                       WHERE user_id=%s AND instance_id=%s GROUP BY status ORDER BY status""",(uid,iid))
        counts={r["status"]:r["count"] for r in cur.fetchall()}
        cur.execute(f"""SELECT {_OPERATION_COLUMNS} FROM operations WHERE user_id=%s AND instance_id=%s
                        ORDER BY updated_at DESC,operation_id LIMIT %s""",(uid,iid,limit+1))
        operations=cur.fetchall()
        cur.execute("""SELECT count(*) FILTER(WHERE lease_until>clock_timestamp()) AS live_leases,
                       count(*) FILTER(WHERE lease_until<=clock_timestamp()) AS expired_leases
                       FROM operations WHERE user_id=%s AND instance_id=%s
                       AND status IN ('RUNNING','CANCEL_REQUESTED','SUSPEND_REQUESTED')""",(uid,iid))
        leases=cur.fetchone()
        cur.execute("""SELECT r.resource_key,sum(r.units)::bigint AS reserved_units,count(*) AS reservations
                       FROM operation_resource_reservations r JOIN operations o USING(operation_id)
                       WHERE o.user_id=%s AND o.instance_id=%s GROUP BY r.resource_key
                       ORDER BY r.resource_key LIMIT 101""",(uid,iid))
        resources=cur.fetchall()
        return {"type":"trusted_operator_health","user_id":str(uid),"instance_id":str(iid),
                "mode":selection["mode"] if selection else "INACTIVE",
                "generation":selection["generation"] if selection else None,"operation_counts":counts,
                "operations":{"records":[_public(r) for r in operations[:limit]],"truncated":len(operations)>limit},
                "leases":dict(leases),"resources":{"records":[dict(r) for r in resources[:100]],"truncated":len(resources)>100},
                "worker_liveness":"NOT_PROBED","global_pool_usage":"NOT_AUTHORIZED_BY_SCOPE",
                "execution_authorized":False,"selection_changed":False}
