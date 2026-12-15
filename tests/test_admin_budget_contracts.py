"""ADM-C8: pure budget edit contracts, no database or provider."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.admin_budget_contracts import EditRequest, RuleKey, apply_edit
from persona_agent.budget_contracts import BudgetSpec, BudgetRule, ProfileBudget


def edit(value):
    return EditRequest(expected_revision="1",expected_registry_revision="2",edit=value).edit


def test_rule_edit_identity_and_zero_limit_preserve_other_settings():
    first = BudgetRule(scope="GLOBAL",metric="REQUESTS",window_seconds=3600,hard_limit=4,p0_reserved=1)
    second = BudgetRule(scope="GLOBAL",metric="TOKENS",window_seconds=3600,soft_limit=100)
    profile = ProfileBudget(profile_id=uuid4(),p0_reserved_slots=1,input_token_bound=1000)
    spec = BudgetSpec(rules=(first,second),profiles=(profile,))
    replaced = first.model_copy(update={"hard_limit":0,"p0_reserved":0})
    changed = apply_edit(spec,edit({"action":"UPSERT_RULE","rule":replaced.model_dump()}))
    assert len(changed.rules)==2 and replaced in changed.rules and second in changed.rules
    assert changed.profiles==spec.profiles
    identity = RuleKey(scope=first.scope,metric=first.metric,window_seconds=first.window_seconds)
    removed = apply_edit(changed,edit({"action":"REMOVE_RULE","identity":identity.model_dump()}))
    assert removed.rules==(second,) and removed.profiles==(profile,)
    with pytest.raises(ValueError):
        apply_edit(removed,edit({"action":"REMOVE_RULE","identity":identity.model_dump()}))


def test_invalid_scope_limit_and_revision_are_rejected():
    rule = {"scope":"GLOBAL","metric":"REQUESTS","window_seconds":60,"hard_limit":1}
    for invalid in (
        {"p0_reserved":2},{"hard_limit":None},{"soft_limit":2},{"hard_limit":True},
        {"window_seconds":59},{"scope":"INSTANCE"},{"target_id":uuid4()},
        {"workload":"CONVERSATION"},{"hard_limit":10**12+1},{"currency":"EUR"},
    ):
        with pytest.raises(ValidationError):
            edit({"action":"UPSERT_RULE","rule":{**rule,**invalid}})
    for revision in ("01","-1",1,str(2**63)):
        with pytest.raises(ValidationError):
            EditRequest(expected_revision="0",expected_registry_revision=revision,
                        edit={"action":"UPSERT_RULE","rule":rule})


def test_profile_settings_replace_and_remove_only_target():
    p1,p2=(ProfileBudget(profile_id=uuid4(),p0_reserved_slots=0) for _ in range(2))
    spec=BudgetSpec(profiles=(p1,p2))
    replacement=p1.model_copy(update={"p0_reserved_slots":2,"input_token_bound":100})
    changed=apply_edit(spec,edit({"action":"UPSERT_PROFILE_BUDGET","profile":replacement.model_dump()}))
    assert set(p.profile_id for p in changed.profiles)=={p1.profile_id,p2.profile_id}
    assert replacement in changed.profiles and p2 in changed.profiles
    removed=apply_edit(changed,edit({"action":"REMOVE_PROFILE_BUDGET","profile_id":p1.profile_id}))
    assert removed.profiles==(p2,)
    with pytest.raises(ValidationError):
        edit({"action":"UPSERT_PROFILE_BUDGET","profile":{"profile_id":p1.profile_id,"input_token_bound":0}})
