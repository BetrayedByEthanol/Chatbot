"""No-driver F3a registry contracts and exact workload eligibility."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.model_registry_contracts import (
    CredentialRef,ProviderConfig,ProviderKind,ModelProfile,ModelCapability,Workload,
    DataClass,RoutingPolicy,RoutingMode,PersonaRestriction,RegistrySpec,
    RegistrySnapshot,RouteRequest,RouteReason,plan_route,OPENAI_ENDPOINT,
)


def fixture_spec():
    local=ProviderConfig(provider_id=uuid4(),kind="OLLAMA",endpoint="http://127.0.0.1:11434")
    cloud=ProviderConfig(provider_id=uuid4(),kind="OPENAI",endpoint=OPENAI_ENDPOINT,
                         credential=CredentialRef(credential_id=uuid4()))
    primary=ModelProfile(profile_id=uuid4(),provider_id=local.provider_id,model="conversation:local",
                         capabilities=("TEXT","STRUCTURED"),allowed_workloads=("CONVERSATION",))
    summary=ModelProfile(profile_id=uuid4(),provider_id=local.provider_id,model="summary:local",
                         capabilities=("TEXT",),allowed_workloads=("LONG_SUMMARY",),max_context_chars=48000)
    coder=ModelProfile(profile_id=uuid4(),provider_id=cloud.provider_id,model="configured-coder",
                       capabilities=("TEXT","STRUCTURED"),allowed_workloads=("TOOL_DEVELOPMENT","CODE_REVIEW"),
                       allowed_data=("SYNTHETIC",))
    policies=(RoutingPolicy(workload="CONVERSATION",mode="FALLBACK",
                  profile_ids=(coder.profile_id,primary.profile_id)),
              RoutingPolicy(workload="LONG_SUMMARY",mode="FIXED",profile_ids=(summary.profile_id,)),
              RoutingPolicy(workload="TOOL_DEVELOPMENT",mode="FIXED",profile_ids=(coder.profile_id,)))
    return RegistrySpec(providers=(local,cloud),profiles=(primary,summary,coder),policies=policies)


def test_separate_profiles_and_data_policy():
    spec=fixture_spec()
    snapshot=RegistrySnapshot(user_id=uuid4(),revision=3,spec=spec)
    primary,summary,coder=spec.profiles
    instance=uuid4()
    def plan(workload,data="PRIVATE",context=512):
        return plan_route(snapshot,RouteRequest(instance_id=instance,workload=workload,
            data_class=data,context_chars=context,output_tokens=256))
    conversation=plan("CONVERSATION","SYNTHETIC")
    assert conversation.eligible==(primary.profile_id,)
    assert conversation.candidates[0].reason==RouteReason.WORKLOAD_DENIED
    assert conversation.registry_revision==3
    assert plan("LONG_SUMMARY",context=24000).eligible==(summary.profile_id,)
    assert plan("LONG_SUMMARY",context=48001).reason==RouteReason.CONTEXT_LIMIT
    assert plan("TOOL_DEVELOPMENT").reason==RouteReason.DATA_DENIED
    assert plan("TOOL_DEVELOPMENT","SYNTHETIC").eligible==(coder.profile_id,)
    assert plan("MEMORY_EXTRACTION").reason==RouteReason.NO_POLICY


def test_persona_can_only_narrow_and_cannot_reorder_global_preference():
    spec=fixture_spec()
    primary,summary,coder=spec.profiles
    local,cloud=spec.providers
    alternative=ModelProfile(profile_id=uuid4(),provider_id=local.provider_id,model="other",
                             capabilities=("TEXT",),allowed_workloads=("CONVERSATION",))
    instance=uuid4()
    policy=RoutingPolicy(workload="CONVERSATION",mode="ADAPTIVE",
                         profile_ids=(primary.profile_id,alternative.profile_id))
    base=spec.model_dump(mode="json")
    base.update(profiles=[p.model_dump(mode="json") for p in (*spec.profiles,alternative)],
                policies=[policy.model_dump(mode="json")])
    restriction=PersonaRestriction(instance_id=instance,workload="CONVERSATION",
                                   profile_ids=(alternative.profile_id,primary.profile_id))
    base["restrictions"]=[restriction.model_dump(mode="json")]
    snapshot=RegistrySnapshot(user_id=uuid4(),revision=1,spec=RegistrySpec.model_validate(base))
    request=RouteRequest(instance_id=instance,workload="CONVERSATION",context_chars=500,output_tokens=32)
    assert plan_route(snapshot,request).eligible==(primary.profile_id,alternative.profile_id)
    base["restrictions"][0]["profile_ids"]=[str(summary.profile_id)]
    with pytest.raises(ValidationError):
        RegistrySpec.model_validate(base)
    base["restrictions"][0]["profile_ids"]=[]
    narrowed=RegistrySnapshot(user_id=snapshot.user_id,revision=2,spec=RegistrySpec.model_validate(base))
    assert not plan_route(narrowed,request).eligible
    assert plan_route(narrowed,request).reason==RouteReason.PERSONA_RESTRICTED


@pytest.mark.parametrize("endpoint",[
    "https://api.openai.com.evil.example/v1","http://api.openai.com/v1",
    "https://key@api.openai.com/v1","https://api.openai.com/v1?redirect=1",
    "https://api.openai.com:443/v1","https://api.openai.com/v1/",
])
def test_unapproved_cloud_origin_rejected(endpoint):
    with pytest.raises(ValidationError):
        ProviderConfig(provider_id=uuid4(),kind="OPENAI",endpoint=endpoint,
                       credential=CredentialRef(credential_id=uuid4()))


@pytest.mark.parametrize("endpoint",[
    "http://localhost:11434","http://192.168.1.1:11434","http://127.0.0.1:80",
    "http://127.0.0.1:11434/other","http://127.0.0.1:11434@evil.example",
])
def test_unapproved_local_origin_rejected(endpoint):
    with pytest.raises(ValidationError):
        ProviderConfig(provider_id=uuid4(),kind="OLLAMA",endpoint=endpoint)


def test_revoked_credentials_and_private_cloud_cannot_validate():
    spec=fixture_spec().model_dump(mode="json")
    spec["profiles"][2]["allowed_data"]=["PRIVATE","SYNTHETIC"]
    with pytest.raises(ValidationError):
        RegistrySpec.model_validate(spec)
    spec["profiles"][2]["allowed_data"]=["SYNTHETIC"]
    spec["revoked_credentials"]=[spec["providers"][1]["credential"]["credential_id"]]
    with pytest.raises(ValidationError):
        RegistrySpec.model_validate(spec)
    spec["providers"][1]["enabled"]=False
    snapshot=RegistrySnapshot(user_id=uuid4(),revision=2,spec=RegistrySpec.model_validate(spec))
    plan=plan_route(snapshot,RouteRequest(instance_id=uuid4(),workload="TOOL_DEVELOPMENT",
        data_class="SYNTHETIC",context_chars=100,output_tokens=32))
    assert plan.reason==RouteReason.PROVIDER_DISABLED


def test_no_raw_credential_field_and_explicit_disable():
    with pytest.raises(ValidationError):
        ProviderConfig.model_validate({"provider_id":str(uuid4()),"kind":"OPENAI",
            "endpoint":OPENAI_ENDPOINT,"credential":{"credential_id":str(uuid4()),"api_key":"secret"}})
    spec=fixture_spec()
    disabled=RegistrySpec(providers=spec.providers,profiles=spec.profiles,
                          policies=(RoutingPolicy(workload="CONVERSATION",mode="DISABLED"),))
    plan=plan_route(RegistrySnapshot(user_id=uuid4(),revision=1,spec=disabled),
        RouteRequest(instance_id=uuid4(),workload="CONVERSATION",context_chars=100,output_tokens=32))
    assert plan.reason==RouteReason.DISABLED and not plan.eligible

def test_optional_profile_settings_preserve_historical_serialization():
    spec=fixture_spec()
    original=spec.model_dump(mode="json")
    # Explicit fixture of the pre-extension field set. Never globally exclude
    # defaults: that would silently change historical command fingerprints.
    assert set(original["profiles"][0])=={
        "profile_id","provider_id","model","enabled","capabilities","allowed_workloads",
        "allowed_data","max_context_chars","max_output_tokens","max_response_chars","max_concurrent"}
    old=RegistrySpec.model_validate(original)
    assert old.profiles[0].timeout_seconds is None and old.profiles[0].thinking is None
    assert old.model_dump(mode="json")==original
    assert RegistrySpec.model_validate_json(old.model_dump_json())==old
    original["profiles"][0].update(timeout_seconds=90,thinking="off")
    configured=RegistrySpec.model_validate(original)
    assert configured.profiles[0].timeout_seconds==90 and configured.profiles[0].thinking=="off"
    assert configured.model_dump(mode="json")==original
    assert "model" not in configured.profiles[0].model_dump(mode="json",exclude={"model"})
    for values in ({"timeout_seconds":0},{"timeout_seconds":301},{"timeout_seconds":True},
                   {"thinking":True},{"thinking":"default"}):
        with pytest.raises(ValidationError):
            ModelProfile.model_validate({**original["profiles"][0],**values})
    original["profiles"][2]["thinking"]="on"
    with pytest.raises(ValidationError,match="only for Ollama"):
        RegistrySpec.model_validate(original)
