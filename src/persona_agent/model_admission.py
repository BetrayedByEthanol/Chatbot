"""Short PostgreSQL admission transactions for registered model requests.

The existing Execution owner still owns operation claims, priorities and
hardware/resource pools. This is a supplemental profile cap on actual local
requests, including synthetic probes. No locks span network IO. A lost
worker leaves an ACTIVE reservation: never infer that timeout or lease
expiry proves the provider stopped. Explicit trusted reconciliation only.
"""
import json
from uuid import UUID,uuid4

from psycopg.rows import dict_row

from .conversation_contracts import ModelUnavailable
from .inference_usage import InferenceUsage
from .model_registry import _current,_scope,_event,REGISTRY_OPERATOR
from .model_registry_contracts import RegistrySnapshot
from .lifecycle import TrustedPlatformActor
from .operation_contracts import require_idle
from .runtime import PermissionDenied


def lock_registry(cur,user_id):
    # NO KEY UPDATE serializes admission/replacement without conflicting
    # with unrelated foreign-key KEY SHARE locks on this user's identity.
    cur.execute("SELECT id FROM users WHERE id=%s FOR NO KEY UPDATE",(user_id,))
    if cur.fetchone() is None:
        raise PermissionDenied("model registry scope unavailable")
    return _current(cur,user_id)


def source_busy(cur,user_id,instance_id,kind,source_id):
    cur.execute("""SELECT 1 FROM model_dispatches WHERE user_id=%s AND instance_id=%s
                   AND source_kind=%s AND source_id=%s AND status='ACTIVE'""",
                (user_id,instance_id,kind,source_id))
    return cur.fetchone() is not None


def profile_available(cur,user_id,profile,*,priority="P0",reserved_slots=0):
    cur.execute("""SELECT count(*) AS n,
                   count(*) FILTER (WHERE priority_class IS DISTINCT FROM 'P0') AS non_p0
                   FROM model_dispatches
                   WHERE user_id=%s AND profile_id=%s AND status='ACTIVE'""",
                (user_id,profile.profile_id))
    row=cur.fetchone()
    return (row["n"]<profile.max_concurrent and
            (priority=="P0" or row["non_p0"]<max(0,profile.max_concurrent-reserved_slots)))


def insert_dispatch(cur,*,dispatch_id,user_id,instance_id,revision,source_kind,source_id,
                    claim_generation,workload,capability,data_class,context_chars,
                    output_tokens,mode,decisions,profile=None,status,reason,
                    priority_class=None,budget_policy_revision=None,context_allocation=None):
    cur.execute("""INSERT INTO model_dispatches(dispatch_id,user_id,instance_id,registry_revision,
                    profile_id,provider_id,workload,capability,data_class,source_kind,source_id,
                    claim_generation,context_chars,output_tokens,routing_mode,decisions,status,reason,
                    priority_class,budget_policy_revision,context_allocation,finished_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s::jsonb,
                          CASE WHEN %s='ACTIVE' THEN NULL ELSE clock_timestamp() END)""",
                (dispatch_id,user_id,instance_id,revision or None,
                 profile.profile_id if profile else None,profile.provider_id if profile else None,
                 workload.value if workload else None,capability.value,data_class.value,
                 source_kind,source_id,claim_generation,context_chars,output_tokens,
                 mode.value if mode else None,json.dumps(decisions),status,reason,
                 priority_class,budget_policy_revision,
                 json.dumps(context_allocation) if context_allocation is not None else None,status))


def finish_dispatch(connection,user_id,instance_id,dispatch_id,*,success,reason,
                    usage=None,duration_ms=None):
    """Finalize result and accounting once, at the same dispatch fence."""
    require_idle(connection)
    if usage is not None and type(usage) is not InferenceUsage:
        raise TypeError("expected normalized inference usage")
    if (usage is None)!=(duration_ms is None) or (duration_ms is not None and
            (type(duration_ms) is not int or not 0<=duration_ms<=2**63-1)):
        raise ValueError("invalid inference duration")
    counts=usage or InferenceUsage()
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        # Serialize actual usage replacement with budget reservations.
        from .execution_budgets import lock_budget_owner
        lock_budget_owner(cur,user_id)
        updated=connection.execute("""UPDATE model_dispatches SET status=%s,reason=%s,finished_at=clock_timestamp(),
                                      usage_version=%s,input_tokens_reported=%s,output_tokens_reported=%s,
                                      cached_input_tokens_reported=%s,reasoning_output_tokens_reported=%s,
                                      invocation_duration_ms=%s
                                      WHERE user_id=%s AND instance_id=%s AND dispatch_id=%s AND status='ACTIVE'""",
            ("SUCCEEDED" if success else "FAILED",reason,1 if usage is not None else None,
             counts.input_tokens,counts.output_tokens,counts.cached_input_tokens,
             counts.reasoning_output_tokens,duration_ms,user_id,instance_id,dispatch_id))
        if updated.rowcount!=1:
            raise ModelUnavailable("registered inference admission no longer current")


def record_owner_commit(cur,dispatch_id,user_id,instance_id,source_kind,source_id,
                        model_id,result_id,*,claim_generation=None):
    """Called only inside the actual owner commit, not by the model.

    Historical profile identity is validated against the immutable snapshot.
    A configuration edit after admitted dispatch does not relabel old output.
    No owner state is changed by this helper except the attribution record.
    """
    if dispatch_id is None:
        return
    cur.execute("""SELECT d.*,r.spec FROM model_dispatches d
                   JOIN model_registry_revisions r ON r.user_id=d.user_id AND r.revision=d.registry_revision
                   WHERE d.dispatch_id=%s AND d.user_id=%s AND d.instance_id=%s
                   FOR UPDATE OF d""",(dispatch_id,user_id,instance_id))
    row=cur.fetchone()
    if (row is None or row["source_kind"]!=source_kind or row["source_id"]!=source_id
        or row["claim_generation"]!=claim_generation or row["status"]!="SUCCEEDED"
        or row["owner_committed_at"] is not None):
        raise ModelUnavailable("invalid registered inference attribution")
    from .model_registry_contracts import RegistrySpec
    spec=RegistrySpec.model_validate(row["spec"])
    profile=next((p for p in spec.profiles if p.profile_id==row["profile_id"]),None)
    if profile is None or profile.model!=model_id:
        raise ModelUnavailable("registered model identity mismatch")
    cur.execute("""UPDATE model_dispatches SET owner_committed_at=clock_timestamp(),owner_result_id=%s
                   WHERE dispatch_id=%s""",(result_id,dispatch_id))


def release_stopped_dispatch(connection,actor,instance_id,dispatch_id):
    """Explicit trusted operator confirmation that the original request stopped.

    Not an automatic timeout reaper. The operator must first stop/verify the
    originating process and provider request; this cannot recall sent data.
    """
    require_idle(connection)
    if (type(actor) is not TrustedPlatformActor or actor.source_id!=REGISTRY_OPERATOR
        or type(instance_id) is not UUID or type(dispatch_id) is not UUID):
        raise PermissionDenied("model dispatch reconciliation requires trusted operator")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _scope(cur,actor.user_id,instance_id)
        lock_registry(cur,actor.user_id)
        cur.execute("""UPDATE model_dispatches SET status='STOPPED',reason='CONFIRMED_STOPPED',
                          finished_at=clock_timestamp()
                       WHERE user_id=%s AND instance_id=%s AND dispatch_id=%s AND status='ACTIVE'
                       RETURNING registry_revision,profile_id""",
                    (actor.user_id,instance_id,dispatch_id))
        row=cur.fetchone()
        if row is None:
            return False
        _event(cur,actor.user_id,instance_id,uuid4(),row["registry_revision"],
               kind="model.dispatch.stopped.v1",detail={"dispatch_id":str(dispatch_id),
                    "profile_id":str(row["profile_id"]),"reason":"CONFIRMED_STOPPED"})
        return True


def dispatch_metadata(cur,user_id,instance_id,*,source_kind=None,source_id=None,limit=32):
    if not 1<=limit<=100:
        raise ValueError("invalid dispatch page bound")
    cur.execute("""SELECT dispatch_id,registry_revision,profile_id,provider_id,workload,capability,
                          data_class,source_kind,source_id,claim_generation,context_chars,output_tokens,
                          routing_mode,decisions,status,reason,created_at,finished_at,
                          priority_class,budget_policy_revision,budget_findings,input_bound_kind,context_allocation,
                          (SELECT input_tokens_reserved FROM model_budget_reservations r
                           WHERE r.dispatch_id=model_dispatches.dispatch_id) AS input_tokens_reserved,
                          (SELECT output_tokens_reserved FROM model_budget_reservations r
                           WHERE r.dispatch_id=model_dispatches.dispatch_id) AS output_tokens_reserved,
                          owner_committed_at,owner_result_id,usage_version,input_tokens_reported,output_tokens_reported,
                          cached_input_tokens_reported,reasoning_output_tokens_reported,invocation_duration_ms
                   FROM model_dispatches WHERE user_id=%s AND instance_id=%s
                   AND (%s::text IS NULL OR source_kind=%s)
                   AND (%s::uuid IS NULL OR source_id=%s)
                   ORDER BY created_at DESC,dispatch_id DESC LIMIT %s""",
                (user_id,instance_id,source_kind,source_kind,source_id,source_id,limit+1))
    rows=cur.fetchall()
    records=[]
    for row in rows[:limit]:
        record=dict(row)
        # Shared-rule findings indicate a crossing but must not disclose
        # exact consumption by sibling persona instances.
        record["budget_findings"]=[
            finding if finding["rule"]["scope"] in ("INSTANCE","OPERATION")
            else {**finding,"projected":None,"unknown":None,"shared_scope":True}
            for finding in record["budget_findings"]]
        records.append(record)
    return {"records":records,"truncated":len(rows)>limit,
            "semantics":"local admission and recorded result; reported token counts are provider metadata, NULL is unknown",
            "usage_semantics":"context_chars and output_tokens are admission size and configured limit, not consumed tokens; duration is local invocation time, not first-token latency"}


def usage_totals(cur,user_id,instance_id,*,limit=64):
    """Metadata-only aggregate; caller must use an existing scoped read guard.

    Counts and sums include failed attempts with reported usage. Unknown is
    never added as zero. Group by exact historical registry revision and
    separate synthetic probes from private workloads. Rejected requests did
    not acquire a dispatch slot and are excluded from consumption totals.
    """
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("invalid usage group bound")
    cur.execute("""SELECT GROUPING(profile_id) AS is_total,registry_revision,profile_id,provider_id,workload,data_class,
                          count(*) AS admitted_attempts,
                          count(*) FILTER (WHERE status='SUCCEEDED') AS succeeded,
                          count(*) FILTER (WHERE status='FAILED') AS failed,
                          count(*) FILTER (WHERE status='ACTIVE') AS active,
                          count(*) FILTER (WHERE status='STOPPED') AS stopped,
                          count(input_tokens_reported) AS input_known_attempts,
                          sum(input_tokens_reported) AS input_tokens_reported,
                          count(output_tokens_reported) AS output_known_attempts,
                          sum(output_tokens_reported) AS output_tokens_reported,
                          count(cached_input_tokens_reported) AS cache_known_attempts,
                          sum(cached_input_tokens_reported) AS cached_input_tokens_reported,
                          count(reasoning_output_tokens_reported) AS reasoning_known_attempts,
                          sum(reasoning_output_tokens_reported) AS reasoning_output_tokens_reported
                   FROM model_dispatches WHERE user_id=%s AND instance_id=%s AND status<>'REJECTED'
                   GROUP BY GROUPING SETS ((),(registry_revision,profile_id,provider_id,workload,data_class))
                   ORDER BY is_total DESC,registry_revision DESC,profile_id,workload,data_class
                   LIMIT %s""",(user_id,instance_id,limit+2))
    total,*groups=cur.fetchall()
    return {"total":dict(total),"groups":[dict(row) for row in groups[:limit]],
            "truncated":len(groups)>limit,
            "semantics":"all retained admitted attempts in this instance; sums include only reported counts, missing attempts remain unknown; subset counts are not additive; no monetary or GPU estimates"}
