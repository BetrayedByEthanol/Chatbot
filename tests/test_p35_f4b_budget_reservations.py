"""Real PostgreSQL candidate admission; no model/network calls."""
from uuid import uuid4

import pytest
psycopg = pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.budget_contracts import (
    BudgetRule, BudgetSpec, BudgetUnavailable, ReplaceBudgets, TokenReservation,
)
from persona_agent.execution_budgets import (
    BUDGET_OPERATOR, lock_budget_owner, read_budgets, replace_budgets, reserve_dispatch,
)
from persona_agent.lifecycle import TrustedPlatformActor
from persona_agent.model_admission import insert_dispatch, finish_dispatch, release_stopped_dispatch
from persona_agent.model_registry_contracts import DataClass, ModelCapability, Workload, RoutingMode
from persona_agent.inference_usage import InferenceUsage
from persona_agent.runtime import PermissionDenied, VersionConflict, IdempotencyConflict
from test_phase1_conversation import actor, call, seed
from test_p35_f3a_model_registry import operator
from test_p35_f3b_runtime_routing import install_models


def budget_operator(uid):
    return TrustedPlatformActor(user_id=uid, source_id=BUDGET_OPERATOR)


def rule(**changes):
    return BudgetRule.model_validate({"scope": "GLOBAL", "metric": "TOKENS",
         "window_seconds": 2678400, "hard_limit": 100, **changes})


def command(iid, *rules, revision=0):
    return ReplaceBudgets(instance_id=iid, request_id=uuid4(), expected_revision=revision,
                          spec=BudgetSpec(rules=rules))


def test_config_revision_scope_replay_and_audit(dsn):
    uid, iid = seed(dsn)
    foreign, other = seed(dsn)
    cmd = command(iid, rule())
    with pytest.raises(PermissionDenied):
        call(dsn, replace_budgets, actor(uid), cmd)
    with pytest.raises(PermissionDenied):
        call(dsn, replace_budgets, budget_operator(foreign), cmd)
    with pytest.raises(PermissionDenied):
        call(dsn, replace_budgets, budget_operator(uid),
             command(iid, rule(scope="INSTANCE", target_id=other)))
    result = call(dsn, replace_budgets, budget_operator(uid), cmd)
    assert result.revision == 1
    assert call(dsn, replace_budgets, budget_operator(uid), cmd) == result
    assert call(dsn, read_budgets, budget_operator(uid), iid) == result
    with pytest.raises(IdempotencyConflict):
        call(dsn, replace_budgets, budget_operator(uid), cmd.model_copy(update={"spec": BudgetSpec()}))
    with pytest.raises(VersionConflict):
        call(dsn, replace_budgets, budget_operator(uid), command(iid, rule()))
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM execution_budget_revisions r
            JOIN outbox o ON r.event_id=o.event_id WHERE r.user_id=%s""", (uid,)).fetchone() == (1,)


def candidate(dsn, uid, iid, profile, *, reserve=True, revision=1):
    dispatch = uuid4()
    with psycopg.connect(dsn, autocommit=True) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        lock_budget_owner(cur, uid)
        insert_dispatch(cur, dispatch_id=dispatch, user_id=uid, instance_id=iid, revision=1,
            source_kind="TURN", source_id=uuid4(), claim_generation=None, workload=Workload.CONVERSATION,
            capability=ModelCapability.TEXT, data_class=DataClass.PRIVATE, context_chars=10,
            output_tokens=20, mode=RoutingMode.FIXED, decisions=[], profile=profile,
            status="ACTIVE", reason="ADMITTED")
        if reserve:
            args = dict(user_id=uid, instance_id=iid, dispatch_id=dispatch,
                        expected_revision=revision, tokens=TokenReservation(input_tokens=40, output_tokens=20))
            result = reserve_dispatch(cur, **args)
            assert reserve_dispatch(cur, **args)["replayed"]
            return dispatch, result
        return dispatch


def test_atomic_limits_reconcile_unknown_and_retry(dsn):
    uid, iid = seed(dsn)
    _, profiles = install_models(dsn, uid, iid, {"CONVERSATION": ("local-chat",)})
    profile = profiles["local-chat"]
    call(dsn, replace_budgets, budget_operator(uid),
         command(iid, rule(hard_limit=120, soft_limit=50), rule(scope="PROFILE", target_id=profile.profile_id)))
    first, findings = candidate(dsn, uid, iid, profile)
    assert len(findings["soft_limits"]) == 1
    with pytest.raises(BudgetUnavailable):
        candidate(dsn, uid, iid, profile)
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM model_dispatches WHERE user_id=%s", (uid,)).fetchone() == (1,)
    call(dsn, finish_dispatch, uid, iid, first, success=True, reason="COMPLETED",
         usage=InferenceUsage(10, 5), duration_ms=1)
    second, _ = candidate(dsn, uid, iid, profile)
    assert call(dsn, release_stopped_dispatch, operator(uid), iid, second)
    # Stopped unknown usage retains the conservative bound.
    with pytest.raises(BudgetUnavailable):
        candidate(dsn, uid, iid, profile)
    call(dsn, replace_budgets, budget_operator(uid), command(iid, rule(hard_limit=200), revision=1))
    with pytest.raises(VersionConflict):
        candidate(dsn, uid, iid, profile)
    third, _ = candidate(dsn, uid, iid, profile, revision=2)
    assert third not in (first, second)


def test_historical_unknown_is_not_free(dsn):
    uid, iid = seed(dsn)
    _, profiles = install_models(dsn, uid, iid, {"CONVERSATION": ("local-chat",)})
    profile = profiles["local-chat"]
    old = candidate(dsn, uid, iid, profile, reserve=False)
    call(dsn, finish_dispatch, uid, iid, old, success=False, reason="MODEL_UNAVAILABLE")
    call(dsn, replace_budgets, budget_operator(uid), command(iid, rule()))
    with pytest.raises(BudgetUnavailable):
        candidate(dsn, uid, iid, profile)


def test_competing_transactions_do_not_oversubscribe(dsn):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    uid, iid = seed(dsn)
    _, profiles = install_models(dsn, uid, iid, {"CONVERSATION": ("local-chat",)})
    profile = profiles["local-chat"]
    call(dsn, replace_budgets, budget_operator(uid), command(iid, rule()))
    barrier = Barrier(2)

    def contender():
        barrier.wait(timeout=10)
        try:
            candidate(dsn, uid, iid, profile)
            return "ADMITTED"
        except BudgetUnavailable:
            return "DENIED"

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(contender) for _ in range(2)]
        outcomes = [f.result(timeout=30) for f in futures]
    assert sorted(outcomes) == ["ADMITTED", "DENIED"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM model_budget_reservations WHERE user_id=%s",
                            (uid,)).fetchone() == (1,)


def test_request_windows_and_instance_scope(dsn):
    uid, iid, other = seed(dsn, two=True)
    _, profiles = install_models(dsn, uid, iid, {"CONVERSATION": ("local-chat",)})
    profile = profiles["local-chat"]
    call(dsn, replace_budgets, budget_operator(uid), command(iid,
         rule(scope="INSTANCE", target_id=iid, metric="REQUESTS", hard_limit=1)))
    first, _ = candidate(dsn, uid, iid, profile)
    with pytest.raises(BudgetUnavailable):
        candidate(dsn, uid, iid, profile)
    # A sibling instance is outside this rule, but still shares the owner.
    candidate(dsn, uid, other, profile)
    # Attribute usage to the original admission window, not completion time.
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("UPDATE model_dispatches SET created_at=created_at-interval '40 days' WHERE dispatch_id=%s",
                     (first,))
    candidate(dsn, uid, iid, profile)
