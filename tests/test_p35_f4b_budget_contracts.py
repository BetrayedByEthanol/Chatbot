import pytest
from uuid import uuid4

from persona_agent.budget_contracts import BudgetRule, BudgetSpec, TokenReservation


def rule(**overrides):
    return BudgetRule.model_validate({"scope": "GLOBAL", "metric": "TOKENS",
        "window_seconds": 3600, "hard_limit": 100, **overrides})


@pytest.mark.parametrize("changes", [
    {"scope": "INSTANCE"}, {"target_id": str(uuid4())}, {"workload": "CONVERSATION"},
    {"soft_limit": 101}, {"hard_limit": None}, {"window_seconds": 0},
    {"hard_limit": True}, {"hard_limit": -1},
])
def test_invalid_rules(changes):
    with pytest.raises(ValueError):
        rule(**changes)


def test_scopes_and_unique_rules():
    r = rule()
    with pytest.raises(ValueError):
        BudgetSpec(rules=(r, r))
    assert len(BudgetSpec(rules=(r, rule(window_seconds=60),
                                rule(scope="WORKLOAD", workload="CONVERSATION"))).rules) == 3
    with pytest.raises(ValueError):
        TokenReservation(input_tokens=True, output_tokens=1)
    with pytest.raises(ValueError):
        TokenReservation(input_tokens=0, output_tokens=1)
