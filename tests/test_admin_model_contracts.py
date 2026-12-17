"""ADM-C3–C6 pure edit contracts, without a database or provider."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.admin_model_contracts import EditRequest, apply_edit, new_reference
from persona_agent.model_registry_contracts import RegistrySnapshot, RegistrySpec, RouteRequest, DataClass, plan_route
from test_p35_f3a_model_contracts import fixture_spec


def snapshot(spec=None):
    return RegistrySnapshot(user_id=uuid4(), revision=1, spec=spec if spec is not None else fixture_spec())


def edit(value):
    return EditRequest(expected_revision="1", edit=value).edit


def change(current, value):
    command = edit(value)
    return apply_edit(current, command, new_reference(current, command))


def test_provider_creation_does_not_accept_credentials_or_unapproved_origins():
    current = snapshot(RegistrySpec())
    pid = uuid4()
    base = dict(action="UPSERT_PROVIDER", provider_id=pid, kind="OPENAI",
                endpoint="https://api.openai.com/v1", enabled=False, timeout_seconds=25)
    command = edit(base)
    ref = new_reference(current, command)
    assert ref is not None
    provider, = apply_edit(current, command, ref).providers
    assert provider.credential.credential_id == ref and not provider.enabled
    assert new_reference(snapshot(RegistrySpec(providers=(provider,))), command) is None
    with pytest.raises(ValueError):
        apply_edit(current, edit({**base, "enabled": True}), ref)
    for invalid in (
        {"endpoint": "https://evil.invalid"}, {"credential": {"credential_id": uuid4()}},
        {"timeout_seconds": 301}, {"enabled": 1}, {"api_key": "must-not-be-accepted"},
    ):
        with pytest.raises(ValidationError):
            edit({**base, **invalid})


def test_edits_preserve_credential_and_reject_dependency_removals():
    current = snapshot()
    local, cloud = current.spec.providers
    result = change(current, dict(action="UPSERT_PROVIDER", provider_id=cloud.provider_id,
        kind="OPENAI", endpoint=cloud.endpoint, enabled=False, timeout_seconds=40))
    assert result.providers[1].credential == cloud.credential
    assert result.profiles == current.spec.profiles and result.policies == current.spec.policies
    assert result.revoked_credentials == current.spec.revoked_credentials
    for value in (
        dict(action="REMOVE_PROVIDER", provider_id=local.provider_id),
        dict(action="REMOVE_PROVIDER", provider_id=cloud.provider_id),
        dict(action="REMOVE_PROFILE", profile_id=current.spec.profiles[0].profile_id),
        dict(action="UPSERT_PROVIDER", provider_id=cloud.provider_id, kind="OLLAMA",
             endpoint=local.endpoint, enabled=False, timeout_seconds=25),
    ):
        with pytest.raises(ValueError):
            change(current, value)
    detached = current.spec.profiles[0].model_copy(update={"profile_id": uuid4()})
    extended = change(current, dict(action="UPSERT_PROFILE", profile=detached.model_dump()))
    assert detached in extended.profiles
    removed = change(snapshot(extended), dict(action="REMOVE_PROFILE", profile_id=detached.profile_id))
    assert removed == current.spec


def test_workload_order_and_narrowing_use_owner_eligibility():
    current = snapshot()
    primary, summary, cloud = current.spec.profiles
    extra = primary.model_copy(update={"profile_id": uuid4(), "model": "second-local"})
    extended = change(current, dict(action="UPSERT_PROFILE", profile=extra.model_dump()))
    policy = dict(workload="CONVERSATION", mode="ADAPTIVE",
                  profile_ids=[extra.profile_id, cloud.profile_id, primary.profile_id])
    routed = change(snapshot(extended), dict(action="UPSERT_POLICY", policy=policy))
    instance = uuid4()
    request = RouteRequest(instance_id=instance, workload="CONVERSATION",
                           context_chars=64, output_tokens=128)
    planned = plan_route(snapshot(routed), request)
    assert planned.eligible == (extra.profile_id, primary.profile_id)
    restricted = change(snapshot(routed), dict(action="UPSERT_RESTRICTION",
        restriction=dict(instance_id=instance, workload="CONVERSATION", profile_ids=[primary.profile_id])))
    assert plan_route(snapshot(restricted), request).eligible == (primary.profile_id,)
    with pytest.raises(ValueError):
        change(snapshot(restricted), dict(action="UPSERT_POLICY",
            policy=dict(workload="CONVERSATION", mode="DISABLED", profile_ids=[])))
    with pytest.raises(ValueError):
        change(snapshot(routed), dict(action="UPSERT_RESTRICTION",
            restriction=dict(instance_id=instance, workload="CONVERSATION", profile_ids=[summary.profile_id])))
    denied = change(snapshot(restricted), dict(action="UPSERT_RESTRICTION",
        restriction=dict(instance_id=instance, workload="CONVERSATION", profile_ids=[])))
    assert not plan_route(snapshot(denied), request).eligible
    cloud_request = RouteRequest(instance_id=instance, workload="TOOL_DEVELOPMENT",
                                 context_chars=64, output_tokens=128)
    assert plan_route(snapshot(routed), cloud_request).reason.value == "DATA_DENIED"
    assert plan_route(snapshot(routed), cloud_request.model_copy(update={"data_class":DataClass.SYNTHETIC})).eligible == (cloud.profile_id,)


def test_revision_bounds_and_no_raw_config_fields():
    value = {"action":"REMOVE_POLICY", "workload":"CONVERSATION"}
    for revision in ("01", "-1", str(2**63-1), 1):
        with pytest.raises(ValidationError):
            EditRequest(expected_revision=revision, edit=value)
    with pytest.raises(ValidationError):
        EditRequest(expected_revision="1", edit=value, user_id=uuid4())


def test_direct_assignment_provisions_one_atomic_graph_and_preserves_advanced_settings():
    current=snapshot(RegistrySpec())
    pid,mid=uuid4(),uuid4()
    value=dict(action="ASSIGN_LOCAL_MODEL",workload="CONVERSATION",provider_id=pid,
        profile_id=mid,endpoint="http://127.0.0.1:11434",model="qwen3.5:9b",
        timeout_seconds=90,thinking="off",structured=True)
    spec=change(current,value)
    assert spec.providers[0].enabled and spec.providers[0].credential is None
    assert spec.profiles[0].profile_id==mid and spec.profiles[0].thinking=="off"
    assert spec.profiles[0].timeout_seconds==90 and spec.policies[0].profile_ids==(mid,)
    revised=change(snapshot(spec),{**value,"timeout_seconds":120})
    assert revised.providers==spec.providers and len(revised.profiles)==1
    assert revised.profiles[0].max_context_chars==spec.profiles[0].max_context_chars
    assert revised.profiles[0].timeout_seconds==120
    with pytest.raises(ValueError):
        change(snapshot(spec),{**value,"workload":"LONG_SUMMARY"})
    with pytest.raises(ValueError):
        change(snapshot(spec),{**value,"provider_id":uuid4()})
    with pytest.raises(ValidationError):
        edit({**value,"endpoint":"https://remote.invalid"})
    with pytest.raises(ValidationError):
        edit({**value,"workload":"COGNITIVE_REFLECTION","structured":False})
    restricted=change(snapshot(spec),dict(action="UPSERT_RESTRICTION",
        restriction=dict(instance_id=uuid4(),workload="CONVERSATION",profile_ids=[mid])))
    with pytest.raises(ValueError):
        change(snapshot(restricted),{**value,"profile_id":uuid4()})
