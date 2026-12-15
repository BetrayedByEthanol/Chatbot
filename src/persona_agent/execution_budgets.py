"""Execution-owned configuration and atomic model reservation primitive.

Registered runtime and probes call reserve_dispatch in admission BEFORE transport.
The dispatch is the sole lifecycle/accounting authority. No separate reaper.
"""
import hashlib
import json
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

from psycopg.rows import dict_row

from .budget_contracts import (
    BudgetMetric, BudgetRule, BudgetScope, BudgetSnapshot, BudgetSpec,
    BudgetUnavailable, ReplaceBudgets, TokenReservation,
)
from .lifecycle import TrustedPlatformActor
from .model_registry import _scope, _current
from .operation_contracts import require_idle
from .runtime import PermissionDenied, VersionConflict, IdempotencyConflict

BUDGET_OPERATOR = "execution.budget.operator"


def lock_budget_owner(cur, user_id):
    # Shared with registry replacement, dispatch admission and reconciliation.
    cur.execute("SELECT id FROM users WHERE id=%s FOR NO KEY UPDATE", (user_id,))
    if cur.fetchone() is None:
        raise PermissionDenied("budget scope unavailable")


def current_budget(cur, user_id):
    cur.execute("""SELECT revision,spec FROM execution_budget_revisions
                   WHERE user_id=%s ORDER BY revision DESC LIMIT 1""", (user_id,))
    row = cur.fetchone()
    return BudgetSnapshot(user_id=user_id, revision=row["revision"] if row else 0,
                          spec=BudgetSpec.model_validate(row["spec"]) if row else BudgetSpec())


def _operator(actor):
    if type(actor) is not TrustedPlatformActor or actor.source_id != BUDGET_OPERATOR:
        raise PermissionDenied("budget provisioning requires trusted Execution operator")


def _event(cur, uid, iid, request_id, revision):
    stream = uuid5(NAMESPACE_URL, f"persona-agent/execution-budget/{uid}/{iid}")
    cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                   VALUES(%s,%s,%s,'execution-budget') ON CONFLICT(stream_id) DO NOTHING""",
                (stream, uid, iid))
    cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                   WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",
                (stream, uid, iid))
    seq = cur.fetchone()["last_sequence"]
    eid = uuid4()
    cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,
                   stream_id,stream_sequence,source_id,trust_level,correlation_id,payload)
                   VALUES(%s,'execution.budget.replaced.v1',1,%s,%s,%s,%s,%s,'TRUSTED_PLATFORM',%s,%s::jsonb)""",
                (eid, uid, iid, stream, seq, BUDGET_OPERATOR, request_id,
                 json.dumps({"budget_revision": revision})))
    cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)", (uuid4(), eid))
    return eid


def replace_budgets(connection, actor, command: ReplaceBudgets):
    require_idle(connection)
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cur:
        return _replace_budgets_in_transaction(cur,actor,command)

def _replace_budgets_in_transaction(cur,actor,command):
    """Owner-internal transaction entry; caller owns the short transaction."""
    _operator(actor)
    if type(command) is not ReplaceBudgets:
        raise TypeError("expected budget replacement contract")
    command = ReplaceBudgets.model_validate_json(command.model_dump_json())
    # Preserve exact replay of F4b commands with default F4c fields.
    canonical = command.model_dump(mode="json")
    if not canonical["spec"]["profiles"]:
        canonical["spec"].pop("profiles")
    for rule in canonical["spec"]["rules"]:
        if not rule["p0_reserved"]:
            rule.pop("p0_reserved")
    fingerprint = hashlib.sha256(json.dumps(canonical,
        sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    uid = actor.user_id
    lock_budget_owner(cur, uid)
    _scope(cur, uid, command.instance_id)
    cur.execute("""SELECT revision,spec,request_sha256 FROM execution_budget_revisions
                   WHERE user_id=%s AND request_id=%s""", (uid, command.request_id))
    prior = cur.fetchone()
    if prior:
        if prior["request_sha256"] != fingerprint:
            raise IdempotencyConflict("budget request identity reused")
        return BudgetSnapshot(user_id=uid, revision=prior["revision"],
                              spec=BudgetSpec.model_validate(prior["spec"]))
    current = current_budget(cur, uid)
    if current.revision != command.expected_revision:
        raise VersionConflict("budget revision changed")
    validate_budget_targets(cur, uid, command.spec, _current(cur, uid).spec)
    revision = current.revision + 1
    eid = _event(cur, uid, command.instance_id, command.request_id, revision)
    cur.execute("""INSERT INTO execution_budget_revisions
                   (user_id,revision,audit_instance_id,request_id,request_sha256,spec,event_id)
                   VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s)""",
                (uid, revision, command.instance_id, command.request_id, fingerprint,
                 command.spec.model_dump_json(), eid))
    return BudgetSnapshot(user_id=uid, revision=revision, spec=command.spec)


def validate_budget_targets(cur, uid, spec, registry):
    """Existing owner target/slot validation, shared with read-only previews."""
    profiles = {p.profile_id: p for p in registry.profiles}
    for config in spec.profiles:
        profile = profiles.get(config.profile_id)
        if profile is None:
            raise PermissionDenied("budget profile unavailable")
        if config.p0_reserved_slots > profile.max_concurrent:
            raise ValueError("P0 slot reserve exceeds profile capacity")
    for rule in spec.rules:
        if rule.scope is BudgetScope.INSTANCE:
            _scope(cur, uid, rule.target_id)
        elif rule.scope is BudgetScope.PROVIDER:
            if rule.target_id not in {p.provider_id for p in registry.providers}:
                raise PermissionDenied("budget provider unavailable")
        elif rule.scope is BudgetScope.PROFILE:
            if rule.target_id not in {p.profile_id for p in registry.profiles}:
                raise PermissionDenied("budget profile unavailable")
        elif rule.scope is BudgetScope.OPERATION:
            cur.execute("SELECT 1 FROM operations WHERE user_id=%s AND operation_id=%s",
                        (uid, rule.target_id))
            if cur.fetchone() is None:
                raise PermissionDenied("budget operation unavailable")

def read_budgets(connection, actor, instance_id):
    require_idle(connection)
    _operator(actor)
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cur:
        _scope(cur, actor.user_id, instance_id)
        return current_budget(cur, actor.user_id)


def _matches(rule: BudgetRule, row):
    return {
        BudgetScope.GLOBAL: True,
        BudgetScope.PROVIDER: rule.target_id == row["provider_id"],
        BudgetScope.PROFILE: rule.target_id == row["profile_id"],
        BudgetScope.WORKLOAD: rule.workload is not None and rule.workload.value == row["workload"],
        BudgetScope.INSTANCE: rule.target_id == row["instance_id"],
        BudgetScope.OPERATION: row["source_kind"] == "OPERATION" and rule.target_id == row["source_id"],
    }[rule.scope]


def _totals(cur, uid, candidate, rule, *, instance_id=None):
    # Fixed UTC epoch-aligned windows; attribute actuals to admission time,
    # including work finishing later. Historical unreserved unknowns are not free.
    predicates = {
        BudgetScope.GLOBAL: ("TRUE", ()),
        BudgetScope.PROVIDER: ("d.provider_id=%s", (rule.target_id,)),
        BudgetScope.PROFILE: ("d.profile_id=%s", (rule.target_id,)),
        BudgetScope.WORKLOAD: ("d.workload=%s", (rule.workload.value if rule.workload else None,)),
        BudgetScope.INSTANCE: ("d.instance_id=%s", (rule.target_id,)),
        BudgetScope.OPERATION: ("d.source_kind='OPERATION' AND d.source_id=%s", (rule.target_id,)),
    }
    predicate, params = predicates[rule.scope]
    # Only fixed SQL fragments above are interpolated; all values are bound.
    cur.execute(f"""SELECT count(*) AS requests,
        COALESCE(sum(COALESCE(d.input_tokens_reported,r.input_tokens_reserved)::bigint
                   + COALESCE(d.output_tokens_reported,r.output_tokens_reserved)::bigint),0) AS tokens,
        count(*) FILTER (WHERE COALESCE(d.input_tokens_reported,r.input_tokens_reserved) IS NULL
                         OR COALESCE(d.output_tokens_reported,r.output_tokens_reserved) IS NULL
                         OR (d.input_bound_kind='ESTIMATED' AND d.input_tokens_reported IS NULL)) AS unknown,
        count(*) FILTER (WHERE d.priority_class IS DISTINCT FROM 'P0') AS non_p0_requests,
        COALESCE(sum(COALESCE(d.input_tokens_reported,r.input_tokens_reserved)::bigint
                   + COALESCE(d.output_tokens_reported,r.output_tokens_reserved)::bigint)
                   FILTER (WHERE d.priority_class IS DISTINCT FROM 'P0'),0) AS non_p0_tokens,
        count(*) FILTER (WHERE d.priority_class IS DISTINCT FROM 'P0' AND
            (COALESCE(d.input_tokens_reported,r.input_tokens_reserved) IS NULL OR
             COALESCE(d.output_tokens_reported,r.output_tokens_reserved) IS NULL
             OR (d.input_bound_kind='ESTIMATED' AND d.input_tokens_reported IS NULL))) AS non_p0_unknown,
        count(*) FILTER (WHERE d.status='ACTIVE') AS active_requests,
        count(*) FILTER (WHERE d.status='STOPPED') AS stopped_requests,
        sum(d.input_tokens_reported) AS input_tokens_reported,
        sum(d.output_tokens_reported) AS output_tokens_reported,
        sum(r.input_tokens_reserved) FILTER (WHERE d.status='ACTIVE') AS active_input_reserved,
        sum(r.output_tokens_reserved) FILTER (WHERE d.status='ACTIVE') AS active_output_reserved,
        count(*) FILTER (WHERE d.input_tokens_reported IS NULL OR d.output_tokens_reported IS NULL)
            AS incomplete_reported_requests
        FROM model_dispatches d LEFT JOIN model_budget_reservations r
             ON r.dispatch_id=d.dispatch_id
        WHERE d.user_id=%s AND d.status<>'REJECTED' AND d.dispatch_id IS DISTINCT FROM %s::uuid
          AND (%s::uuid IS NULL OR d.instance_id=%s)
          AND d.created_at >= to_timestamp(floor(extract(epoch FROM %s::timestamptz)/%s)*%s)
          AND d.created_at < to_timestamp((floor(extract(epoch FROM %s::timestamptz)/%s)+1)*%s)
          AND {predicate}""",
        (uid, candidate["dispatch_id"], instance_id, instance_id, candidate["created_at"], rule.window_seconds, rule.window_seconds,
         candidate["created_at"], rule.window_seconds, rule.window_seconds, *params))
    return cur.fetchone()


def reserve_dispatch(cur, *, user_id: UUID, instance_id: UUID, dispatch_id: UUID,
                     expected_revision: int, tokens: TokenReservation):
    """Internal admission transaction primitive; never call after transport.

    Caller must insert a new ACTIVE dispatch under the same user lock and
    transaction and roll back on BudgetUnavailable. F4c owns call-site wiring.
    Duplicate identity is idempotent only for the exact same pinned bounds.
    Returns soft-limit findings, not authorization to execute or disclose data.
    """
    if type(tokens) is not TokenReservation:
        raise TypeError("expected token reservation contract")
    tokens = TokenReservation.model_validate_json(tokens.model_dump_json())
    lock_budget_owner(cur, user_id)
    cur.execute("""SELECT * FROM model_dispatches WHERE user_id=%s AND instance_id=%s
                   AND dispatch_id=%s AND status='ACTIVE' FOR UPDATE""",
                (user_id, instance_id, dispatch_id))
    row = cur.fetchone()
    if row is None:
        raise BudgetUnavailable("dispatch is not active in scope")
    cur.execute("SELECT * FROM model_budget_reservations WHERE dispatch_id=%s", (dispatch_id,))
    prior = cur.fetchone()
    if prior:
        if (prior["budget_revision"], prior["input_tokens_reserved"], prior["output_tokens_reserved"]) != (
                expected_revision, tokens.input_tokens, tokens.output_tokens):
            raise IdempotencyConflict("reservation identity reused")
        return {"revision": expected_revision, "replayed": True, "soft_limits": None}
    current = current_budget(cur, user_id)
    if not current.revision or current.revision != expected_revision:
        raise VersionConflict("budget revision changed or unconfigured")
    if row["output_tokens"] is not None and tokens.output_tokens < row["output_tokens"]:
        raise BudgetUnavailable("reservation below dispatch output cap")
    alerts = []
    for rule in current.spec.rules:
        if not _matches(rule, row):
            continue
        totals = _totals(cur, user_id, row, rule)
        unknown = rule.metric is BudgetMetric.TOKENS and totals["unknown"] > 0
        projected = (totals["requests"] + 1 if rule.metric is BudgetMetric.REQUESTS
                     else totals["tokens"] + tokens.input_tokens + tokens.output_tokens)
        if rule.hard_limit is not None and (unknown or projected > rule.hard_limit):
            raise BudgetUnavailable("applicable hard budget unavailable")
        if rule.p0_reserved and row["priority_class"] != "P0":
            non_p0 = (totals["non_p0_requests"] + 1 if rule.metric is BudgetMetric.REQUESTS
                      else totals["non_p0_tokens"] + tokens.input_tokens + tokens.output_tokens)
            if (rule.metric is BudgetMetric.TOKENS and totals["non_p0_unknown"] > 0
                    or non_p0 > rule.hard_limit - rule.p0_reserved):
                raise BudgetUnavailable("P0 budget reserve protected")
        if rule.soft_limit is not None and (unknown or projected > rule.soft_limit):
            alerts.append({"rule": rule.model_dump(mode="json"),
                           "projected": None if unknown else int(projected), "unknown": unknown})
    cur.execute("""INSERT INTO model_budget_reservations
                   (dispatch_id,user_id,instance_id,budget_revision,input_tokens_reserved,output_tokens_reserved)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (dispatch_id, user_id, instance_id, current.revision,
                 tokens.input_tokens, tokens.output_tokens))
    return {"revision": current.revision, "replayed": False, "soft_limits": alerts}


def profile_budget(snapshot, profile_id):
    return next((p for p in snapshot.spec.profiles if p.profile_id == profile_id), None)


def dispatch_priority(cur, user_id, instance_id, source_kind, source_id, claim_generation):
    # Trusted owner binding; never workload/model output supplied priority.
    if source_kind == "TURN":
        return "P0"
    if source_kind == "OPERATION":
        cur.execute("""SELECT priority_class FROM operations WHERE user_id=%s AND instance_id=%s
                       AND operation_id=%s AND claim_generation=%s AND status='RUNNING'""",
                    (user_id, instance_id, source_id, claim_generation))
        row = cur.fetchone()
        if row is None:
            from .operation_contracts import StaleOperation
            raise StaleOperation("registered operation priority unavailable")
        return row["priority_class"]
    return "P1"  # deliveries, reviews and operator probes


def reserve_live_dispatch(cur, snapshot, *, user_id, instance_id, dispatch_id,
                          profile, context_chars, output_tokens, schema_chars=0):
    """Called under the registry/user lock, in the ACTIVE insertion savepoint.

    Hard token rules require an explicitly configured provider input bound.
    Request-only/soft policies can use an estimate, never a measured count.
    A revision of zero retains F3 behavior (no configured budget).
    """
    if not snapshot.revision:
        return
    config = profile_budget(snapshot, profile.profile_id)
    cur.execute("SELECT * FROM model_dispatches WHERE dispatch_id=%s AND user_id=%s AND instance_id=%s",
                (dispatch_id, user_id, instance_id))
    row = cur.fetchone()
    applicable = [r for r in snapshot.spec.rules if _matches(r, row)]
    bound = config.input_token_bound if config else None
    if bound is None and any(r.metric is BudgetMetric.TOKENS and r.hard_limit is not None
                             for r in applicable):
        raise BudgetUnavailable("hard token budget requires configured input bound")
    estimate = min(2**31-1, 4*(context_chars + schema_chars) + 4096)
    result = reserve_dispatch(cur, user_id=user_id, instance_id=instance_id,
        dispatch_id=dispatch_id, expected_revision=snapshot.revision,
        tokens=TokenReservation(input_tokens=bound or estimate, output_tokens=output_tokens))
    cur.execute("""UPDATE model_dispatches SET budget_policy_revision=%s,
                   budget_findings=%s::jsonb, input_bound_kind=%s WHERE dispatch_id=%s""",
                (snapshot.revision, json.dumps(result["soft_limits"]),
                 "CONFIGURED" if bound is not None else "ESTIMATED", dispatch_id))


def window_projection(cur, uid, rule, now, *, instance_id=None, scope_complete=False):
    """The same admission window/accounting math, for authorized read views.

    An instance-only inspection must pass scope_complete=False for shared
    rules; trusted user-wide configuration may observe complete totals.
    """
    from datetime import datetime, timedelta, timezone
    totals={key:None if value is None else int(value)
            for key,value in _totals(cur,uid,{"dispatch_id":None,"created_at":now},
                                     rule,instance_id=instance_id).items()}
    start=datetime.fromtimestamp(int(now.timestamp())//rule.window_seconds*rule.window_seconds,timezone.utc)
    unknown=rule.metric is BudgetMetric.TOKENS and totals["unknown"]>0
    used=totals["requests"] if rule.metric is BudgetMetric.REQUESTS else totals["tokens"]
    return {"rule":rule.model_dump(mode="json"),"window_start":start,
            "window_end":start+timedelta(seconds=rule.window_seconds),
            "totals":totals,"scope_complete":scope_complete,
            "accounted_unit":rule.metric.value,"accounted_unknown":unknown,
            "hard_remaining":max(0,rule.hard_limit-int(used)) if scope_complete and not unknown
                and rule.hard_limit is not None else None,
            "non_p0_remaining":max(0,min(rule.hard_limit-int(used),
                rule.hard_limit-rule.p0_reserved-int(totals["non_p0_requests"]
                if rule.metric is BudgetMetric.REQUESTS else totals["non_p0_tokens"])))
                if scope_complete and not unknown and rule.hard_limit is not None else None,
            "soft_exceeded":used>rule.soft_limit if scope_complete and not unknown
                and rule.soft_limit is not None else None}


def inspect_budgets(connection, token, instance_id):
    """F1 metadata read, never a user-global cross-persona consumption report."""
    from .inspection import _authorized_read, InspectionAction
    from .model_admission import dispatch_metadata

    def query(cur, identity):
        uid,iid=identity.user_id,identity.instance_id
        snapshot=current_budget(cur,uid)
        if not snapshot.revision:
            return {"view":"budgets","available":False,"reason":"no configured budget policy"}
        cur.execute("SELECT clock_timestamp() AS now")
        now=cur.fetchone()["now"]
        rules=[]
        for rule in snapshot.spec.rules:
            if rule.scope is BudgetScope.INSTANCE and rule.target_id!=iid:
                continue
            if rule.scope is BudgetScope.OPERATION:
                cur.execute("SELECT 1 FROM operations WHERE user_id=%s AND instance_id=%s AND operation_id=%s",
                            (uid,iid,rule.target_id))
                if cur.fetchone() is None:
                    continue
            projected=window_projection(cur,uid,rule,now,instance_id=iid,
                scope_complete=rule.scope in (BudgetScope.INSTANCE,BudgetScope.OPERATION))
            # Preserve the existing inspection view and sibling-scope privacy.
            projected["instance_totals"]=projected.pop("totals")
            projected.pop("accounted_unknown")
            rules.append(projected)
        cur.execute("""SELECT d.profile_id,count(*) AS active_requests,
                       count(*) FILTER (WHERE d.priority_class IS DISTINCT FROM 'P0') AS active_non_p0
                       FROM model_dispatches d WHERE user_id=%s AND instance_id=%s AND status='ACTIVE'
                       GROUP BY d.profile_id ORDER BY d.profile_id LIMIT 129""",(uid,iid))
        active=cur.fetchall()
        return {"view":"budgets","available":True,"budget_revision":snapshot.revision,
                "as_of":now,"rules":rules,
                "profile_configuration":[p.model_dump(mode="json") for p in snapshot.spec.profiles],
                "instance_active_profiles":{"records":[dict(r) for r in active[:128]],"truncated":len(active)>128},
                "dispatches":dispatch_metadata(cur,uid,iid),
                "monetary_cost":None,"currency":None,"rate_revision":None,
                "semantics":"instance-only consumption; shared rule remaining is withheld; tokens combine known reports and reservation bounds, unknown is explicit; not physical GPU usage"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)
