"""Read-only aggregate deployment health; distinct explicit local host authority.

No user, instance, operation, worker identifier, payload, error body or
provider credential is returned. Process liveness is a separate host probe.
"""
from dataclasses import dataclass
from uuid import UUID
from psycopg.rows import dict_row
from .operation_contracts import require_idle
from .runtime import PermissionDenied

@dataclass(frozen=True,slots=True)
class GlobalHealthAuthority:
    principal_id:UUID

def read_global_health(connection,authority,*,after=None,limit=50):
    require_idle(connection)
    if type(authority) is not GlobalHealthAuthority or type(authority.principal_id) is not UUID:
        raise PermissionDenied("explicit global health operator authority required")
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("invalid pool page bound")
    if after is not None and (type(after) is not str or not 1<=len(after)<=128 or "\x00" in after):
        raise ValueError("invalid resource pool cursor")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur.execute("SET LOCAL lock_timeout='1s'")
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute("SELECT transaction_timestamp() AS observed_at")
        observed=cur.fetchone()["observed_at"]
        cur.execute("""SELECT priority_class,status,count(*) AS count,
                       count(*) FILTER(WHERE status IN ('QUEUED','RETRY_WAIT') AND eligible_at<=%s) AS time_due,
                       count(*) FILTER(WHERE status IN ('QUEUED','RETRY_WAIT') AND eligible_at>%s) AS future,
                       count(*) FILTER(WHERE lease_until>%s) AS live_leases,
                       count(*) FILTER(WHERE lease_until<=%s) AS expired_leases,
                       count(DISTINCT worker_id) FILTER(WHERE lease_until>%s) AS live_claim_worker_ids,
                       count(*) FILTER(WHERE status IN ('COMPLETED','FAILED','BLOCKED','CANCELLED','OUTCOME_UNKNOWN')
                           AND updated_at>=%s-interval '5 minutes') AS recent_terminal
                       FROM operations GROUP BY priority_class,status ORDER BY priority_class,status""",
                    (observed,observed,observed,observed,observed,observed))
        counts=[dict(r) for r in cur.fetchall()]
        cur.execute("""SELECT p.resource_key,p.capacity_units,p.p0_reserved_units,p.active_units,p.active_non_p0_units,
                       coalesce(sum(r.units),0)::bigint AS recorded_reserved_units,
                       coalesce(sum(r.units) FILTER(WHERE o.priority_class<>'P0'),0)::bigint AS recorded_non_p0_units,
                       coalesce(sum(r.units) FILTER(WHERE o.status='OUTCOME_UNKNOWN'),0)::bigint AS quarantined_units
                       FROM (SELECT * FROM execution_resource_pools WHERE (%s::text IS NULL OR resource_key>%s)
                             ORDER BY resource_key LIMIT %s) p
                       LEFT JOIN operation_resource_reservations r USING(resource_key)
                       LEFT JOIN operations o ON o.operation_id=r.operation_id
                       GROUP BY p.resource_key,p.capacity_units,p.p0_reserved_units,p.active_units,p.active_non_p0_units
                       ORDER BY p.resource_key""",(after,after,limit+1))
        pools=cur.fetchall()
        records=[]
        for r in pools[:limit]:
            item=dict(r)
            item["free_units"]=r["capacity_units"]-r["active_units"]
            item["non_p0_headroom"]=min(item["free_units"],r["capacity_units"]-r["p0_reserved_units"]-r["active_non_p0_units"])
            item["accounting_matches"]=(r["active_units"]==r["recorded_reserved_units"]
                                        and r["active_non_p0_units"]==r["recorded_non_p0_units"])
            records.append(item)
        return {"type":"global_operator_health","principal_id":str(authority.principal_id),
                "observed_at":observed.isoformat(),"operation_counts":counts,
                "resource_pools":{"records":records,"truncated":len(pools)>limit,
                    "next_after":records[-1]["resource_key"] if len(pools)>limit else None},
                "worker_liveness":"NOT_PROBED","progress_semantics":"stored P0 state and recent terminal updates; worker ID counts are per group, not heartbeat or process liveness",
                "time_due_semantics":"time eligibility only; owner, lease, policy and resource gates still required",
                "execution_authorized":False,"selection_changed":False,"read_only":True}
