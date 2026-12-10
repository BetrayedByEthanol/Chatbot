from uuid import uuid4

import pytest

from persona_agent.budget_contracts import BudgetRule, BudgetSpec, ProfileBudget


def test_p0_reserve_validation():
    base=dict(scope="GLOBAL",metric="REQUESTS",window_seconds=60,hard_limit=10)
    assert BudgetRule(**base,p0_reserved=10).p0_reserved==10
    for value in (11,-1,True):
        with pytest.raises(ValueError):
            BudgetRule(**base,p0_reserved=value)
    with pytest.raises(ValueError):
        BudgetRule(scope="GLOBAL",metric="REQUESTS",window_seconds=60,soft_limit=10,p0_reserved=1)


def test_profile_bounds_are_strict_and_unique():
    pid=uuid4()
    config=ProfileBudget(profile_id=pid,p0_reserved_slots=1,input_token_bound=100)
    with pytest.raises(ValueError):
        BudgetSpec(profiles=(config,config))
    with pytest.raises(ValueError):
        ProfileBudget(profile_id=pid,input_token_bound=True)
    with pytest.raises(ValueError):
        ProfileBudget(profile_id=pid,p0_reserved_slots=129)
