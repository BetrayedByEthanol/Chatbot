"""ADM-2C: trusted user-wide budget configuration and accounting projection.

Read-only projections over the existing Execution/dispatch ledger; neither
inspection tokens nor runtime operator sessions acquire this authority.
"""
from contextlib import contextmanager
import hmac
from uuid import uuid4

from psycopg.rows import dict_row

from .admin_budget_contracts import Inventory, Windows, Usage, EditPlan, apply_edit
from .admin_configuration import (
    BudgetChange, _authority, preview_configuration, apply_configuration, configuration_receipt,
)
from .budget_contracts import ReplaceBudgets
from .execution_budgets import current_budget, validate_budget_targets, window_projection, profile_budget
from .local_admin_core import _connect
from .model_registry import _scope, _current
from .runtime import PermissionDenied, VersionConflict


def _count(value):
    return None if value is None else str(int(value))


def _counts(row, fields):
    return {key: _count(value) if key in fields else value for key, value in row.items()}


def _usage_groups(cur, uid):
    """Measured values only, with distinct cumulative reservation bounds.

    The group includes all retained admitted attempts; unknown samples and
    stopped/active requests are not interpreted as zero-cost invocations.
    """
    cur.execute("""SELECT d.workload,d.data_class,d.source_kind,
        count(*) AS admitted_attempts,
        count(*) FILTER (WHERE d.status='SUCCEEDED') AS succeeded,
        count(*) FILTER (WHERE d.status='FAILED') AS failed,
        count(*) FILTER (WHERE d.status='ACTIVE') AS active,
        count(*) FILTER (WHERE d.status='STOPPED') AS stopped,
        count(d.input_tokens_reported) AS input_known_attempts,
        sum(d.input_tokens_reported) AS input_tokens_reported,
        count(d.output_tokens_reported) AS output_known_attempts,
        sum(d.output_tokens_reported) AS output_tokens_reported,
        count(d.cached_input_tokens_reported) AS cache_known_attempts,
        sum(d.cached_input_tokens_reported) AS cached_input_tokens_reported,
        count(d.reasoning_output_tokens_reported) AS reasoning_known_attempts,
        sum(d.reasoning_output_tokens_reported) AS reasoning_output_tokens_reported,
        sum(r.input_tokens_reserved) FILTER (WHERE d.input_bound_kind='CONFIGURED') AS configured_input_reserved,
        count(r.input_tokens_reserved) FILTER (WHERE d.input_bound_kind='CONFIGURED') AS configured_input_samples,
        sum(r.input_tokens_reserved) FILTER (WHERE d.input_bound_kind='ESTIMATED') AS estimated_input_reserved,
        count(r.input_tokens_reserved) FILTER (WHERE d.input_bound_kind='ESTIMATED') AS estimated_input_samples,
        sum(r.input_tokens_reserved) FILTER (WHERE d.input_bound_kind IS NULL) AS unclassified_input_reserved,
        count(r.input_tokens_reserved) FILTER (WHERE d.input_bound_kind IS NULL) AS unclassified_input_samples,
        sum(r.output_tokens_reserved) AS output_tokens_reserved,
        count(r.output_tokens_reserved) AS output_reserved_samples,
        count(d.invocation_duration_ms) AS latency_samples,
        min(d.invocation_duration_ms) AS latency_min_ms,
        max(d.invocation_duration_ms) AS latency_max_ms,
        round(avg(d.invocation_duration_ms),2) AS latency_mean_ms
        FROM model_dispatches d LEFT JOIN model_budget_reservations r ON r.dispatch_id=d.dispatch_id
        WHERE d.user_id=%s AND d.status<>'REJECTED'
        GROUP BY d.workload,d.data_class,d.source_kind
        ORDER BY d.workload,d.data_class,d.source_kind LIMIT 101""",(uid,))
    rows = cur.fetchall()
    records = []
    for row in rows[:100]:
        record = {key: value if key in ("workload","data_class","source_kind") else _count(value)
                  for key,value in row.items()}
        record["latency_mean_ms"] = (None if row["latency_mean_ms"] is None
                                     else format(row["latency_mean_ms"],"f"))
        records.append(record)
    return records, len(rows)>100


def _active_profiles(cur, uid, registry, budget):
    cur.execute("""SELECT profile_id,count(*) AS active_requests,
        count(*) FILTER (WHERE priority_class IS DISTINCT FROM 'P0') AS active_non_p0
        FROM model_dispatches WHERE user_id=%s AND status='ACTIVE' AND profile_id IS NOT NULL
        GROUP BY profile_id ORDER BY profile_id LIMIT 129""",(uid,))
    rows = cur.fetchall()
    active = {row["profile_id"]:row for row in rows}
    configured = {p.profile_id:p for p in registry.spec.profiles}
    ids = sorted(configured.keys() | active.keys(),key=str)
    result = []
    for pid in ids[:128]:
        p = configured.get(pid)
        settings = profile_budget(budget,pid)
        n = active[pid]["active_requests"] if pid in active else 0
        non_p0 = active[pid]["active_non_p0"] if pid in active else 0
        slots = settings.p0_reserved_slots if settings else 0
        limit = p.max_concurrent if p else None
        # These are observed free slots, not a grant or route decision.
        result.append(dict(profile_id=pid, configured_limit=limit,
            configured_p0_reserved_slots=slots if p else None,
            active_requests=str(n),active_non_p0=str(non_p0),
            available_slots=str(max(0,limit-n)) if p else None,
            non_p0_available_slots=str(max(0,min(limit-n,limit-slots-non_p0))) if p else None))
    # If the aggregate query was truncated, a configured profile absent
    # from that page cannot be asserted idle. Omit those unobserved rows.
    if len(rows)>128:
        result = [record for record in result if record["profile_id"] in active]
    return result,len(rows)>128 or len(ids)>128


def _dispatches(cur, uid):
    cur.execute("""SELECT d.dispatch_id,d.instance_id,d.registry_revision,d.budget_policy_revision,
        d.profile_id,d.provider_id,d.workload,d.data_class,d.source_kind,d.priority_class,
        d.status,d.reason,d.created_at,d.finished_at,d.input_bound_kind,
        r.input_tokens_reserved,r.output_tokens_reserved,
        d.input_tokens_reported,d.output_tokens_reported,d.cached_input_tokens_reported,
        d.reasoning_output_tokens_reported,d.invocation_duration_ms,
        coalesce(jsonb_array_length(d.budget_findings),0) AS soft_limit_findings
        FROM model_dispatches d LEFT JOIN model_budget_reservations r ON r.dispatch_id=d.dispatch_id
        WHERE d.user_id=%s ORDER BY d.created_at DESC,d.dispatch_id DESC LIMIT 33""",(uid,))
    rows = cur.fetchall()
    numeric = {"registry_revision","budget_policy_revision","input_tokens_reserved",
        "output_tokens_reserved","input_tokens_reported","output_tokens_reported",
        "cached_input_tokens_reported","reasoning_output_tokens_reported",
        "invocation_duration_ms","soft_limit_findings"}
    return [_counts(row,numeric) for row in rows[:32]],len(rows)>32


class BudgetAdmin:
    def __init__(self, *, dsn, authority):
        _authority(authority)
        if not dsn:
            raise ValueError("trusted budget configuration unavailable")
        self.authority = authority
        self._dsn = dsn

    @contextmanager
    def _read(self):
        # A consistent observation without the admission lock. Bounded
        # statements and rows; no external I/O or persistent view state.
        with _connect(self._dsn) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            _scope(cur,self.authority.user_id,self.authority.instance_id)
            yield cur

    def _snapshots(self, cur):
        uid = self.authority.user_id
        return current_budget(cur,uid),_current(cur,uid)

    def inventory(self):
        with self._read() as cur:
            budget,registry = self._snapshots(cur)
            return Inventory(user_id=budget.user_id,audit_instance_id=self.authority.instance_id,
                revision=str(budget.revision),registry_revision=str(registry.revision),spec=budget.spec)

    @staticmethod
    def _check(budget,registry,request):
        if (budget.revision!=int(request.expected_revision) or
                registry.revision!=int(request.expected_registry_revision)):
            raise VersionConflict("budget or registry preview stale")

    def _change(self, plan):
        with self._read() as cur:
            budget,registry = self._snapshots(cur)
            self._check(budget,registry,plan)
            spec = apply_edit(budget.spec,plan.edit)
            validate_budget_targets(cur,budget.user_id,spec,registry.spec)
            return BudgetChange(action="REPLACE_BUDGETS",command=ReplaceBudgets(
                instance_id=self.authority.instance_id,request_id=plan.request_id,
                expected_revision=budget.revision,spec=spec))

    def prepare(self, request):
        draft = EditPlan(**request.model_dump(),request_id=uuid4(),approval_sha256="0"*64)
        change = self._change(draft)
        with _connect(self._dsn) as conn:
            preview = preview_configuration(conn,self.authority,change)
        if not preview["expected_revision_matches"]:
            raise VersionConflict("budget preview stale")
        return EditPlan(**{**draft.model_dump(),"approval_sha256":preview["approval_sha256"]})

    def receipt(self, plan):
        with _connect(self._dsn) as conn:
            receipt = configuration_receipt(conn,self.authority,plan.request_id)
        if receipt.action!="REPLACE_BUDGETS" or not hmac.compare_digest(
                receipt.approval_sha256,plan.approval_sha256):
            raise PermissionDenied("budget receipt unavailable")
        return receipt

    def apply(self, approval):
        if approval.confirmed is not True:
            raise PermissionDenied("confirmation required")
        plan = approval.plan
        try:
            prior = self.receipt(plan)
        except PermissionDenied:
            prior = None
        if prior is not None:
            return prior.model_copy(update={"replayed":True})
        change = self._change(plan)
        with _connect(self._dsn) as conn:
            return apply_configuration(conn,self.authority,change,
                confirmed_sha256=plan.approval_sha256,
                expected_registry_revision=int(plan.expected_registry_revision))

    def windows(self, request):
        with self._read() as cur:
            budget,registry = self._snapshots(cur)
            self._check(budget,registry,request)
            cur.execute("SELECT transaction_timestamp() AS now")
            now=cur.fetchone()["now"]
            records=[]
            for rule in budget.spec.rules[request.offset:request.offset+16]:
                row=window_projection(cur,budget.user_id,rule,now,scope_complete=True)
                totals=row["totals"]
                records.append(dict(rule=rule,window_start=row["window_start"],window_end=row["window_end"],
                    totals={key:_count(value) for key,value in totals.items()},
                    hard_remaining=_count(row["hard_remaining"]),non_p0_remaining=_count(row["non_p0_remaining"]),
                    soft_exceeded=row["soft_exceeded"],accounted_unknown=row["accounted_unknown"]))
            next_offset=request.offset+16 if request.offset+16<len(budget.spec.rules) else None
            return Windows(audit_instance_id=self.authority.instance_id,revision=str(budget.revision),
                registry_revision=str(registry.revision),as_of=now,records=records,next_offset=next_offset)

    def usage(self):
        with self._read() as cur:
            budget,registry=self._snapshots(cur)
            cur.execute("SELECT transaction_timestamp() AS now")
            now=cur.fetchone()["now"]
            groups,truncated=_usage_groups(cur,budget.user_id)
            active,active_truncated=_active_profiles(cur,budget.user_id,registry,budget)
            dispatches,dispatches_truncated=_dispatches(cur,budget.user_id)
            return Usage(audit_instance_id=self.authority.instance_id,as_of=now,
                revision=str(budget.revision),registry_revision=str(registry.revision),
                groups=groups,groups_truncated=truncated,active_profiles=active,
                active_profiles_truncated=active_truncated,dispatches=dispatches,
                dispatches_truncated=dispatches_truncated)
