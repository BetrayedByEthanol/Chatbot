"""PostgreSQL: immutable registry, scoped operator provisioning and probes."""
from uuid import uuid4
import json
import io

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.lifecycle import TrustedPlatformActor
from persona_agent.model_registry import (
    REGISTRY_OPERATOR,replace_registry,read_registry,inspect_models,plan_current_route,
)
from persona_agent.model_registry_contracts import (
    ReplaceRegistry,RegistrySpec,PersonaRestriction,RouteRequest,Workload,
)
from persona_agent.model_probe import probe_model,PROBE_MESSAGES
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from persona_agent.conversation_contracts import ModelUnavailable
from test_phase1_conversation import actor,seed,call,FakeGateway
from test_p35_f1_inspection import snapshot
from test_p35_f2a_developer_cli import credential,cli
from test_p35_f3a_model_contracts import fixture_spec


def operator(uid):
    return TrustedPlatformActor(user_id=uid,source_id=REGISTRY_OPERATOR)


def replace_command(instance,spec,revision=0):
    return ReplaceRegistry(instance_id=instance,request_id=uuid4(),expected_revision=revision,spec=spec)


def test_registry_revision_replay_cross_scope_and_redacted_cli(dsn):
    uid,active,inactive=seed(dsn,two=True)
    foreign,other=seed(dsn)
    spec=fixture_spec()
    token=credential(dsn,uid,inactive)
    before=snapshot(dsn,uid)
    assert call(dsn,read_registry,operator(uid),inactive).revision==0
    cmd=replace_command(inactive,spec)
    with pytest.raises(PermissionDenied):
        call(dsn,replace_registry,actor(uid),cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,replace_registry,operator(foreign),cmd)
    result=call(dsn,replace_registry,operator(uid),cmd)
    assert result.revision==1
    assert call(dsn,replace_registry,operator(uid),cmd)==result
    with pytest.raises(IdempotencyConflict):
        call(dsn,replace_registry,operator(uid),cmd.model_copy(update={"spec":RegistrySpec()}))
    with pytest.raises(VersionConflict):
        call(dsn,replace_registry,operator(uid),replace_command(inactive,spec))
    assert call(dsn,read_registry,operator(uid),active)==result
    assert call(dsn,read_registry,operator(foreign),other).revision==0
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_models,token.token,other)
    code,out,err=cli(dsn,inactive,token,"inspect","models","--format","json")
    assert code==0 and not err
    value=json.loads(out)
    assert value["registry_revision"]==1 and len(value["profiles"])==3
    assert spec.profiles[2].model not in out
    assert str(spec.providers[1].credential.credential_id) not in out
    assert spec.providers[1].endpoint not in out
    # Provisioning has its own event, but does not touch persona execution.
    after=snapshot(dsn,uid)
    assert after[:2]==before[:2] and after[3:]==before[3:]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM model_registry_revisions WHERE user_id=%s",(uid,)).fetchone()==(1,)
        assert conn.execute("""SELECT count(*) FROM model_registry_revisions r JOIN outbox o
                               ON o.event_id=r.event_id WHERE r.user_id=%s""",(uid,)).fetchone()==(1,)


def test_atomic_credential_rotation_and_monotonic_revocation(dsn):
    uid,iid=seed(dsn)
    spec=fixture_spec()
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    old=spec.providers[1].credential.credential_id
    data=spec.model_dump(mode="json")
    new=uuid4()
    data["providers"][1]["credential"]["credential_id"]=str(new)
    with pytest.raises(VersionConflict):
        call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(data),1))
    data["revoked_credentials"]=[str(old)]
    updated=call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(data),1))
    assert updated.revision==2 and updated.spec.providers[1].credential.credential_id==new
    with pytest.raises(VersionConflict):
        call(dsn,replace_registry,operator(uid),replace_command(iid,spec,2))
    with psycopg.connect(dsn,autocommit=True) as conn:
        saved=conn.execute("SELECT spec FROM model_registry_revisions WHERE user_id=%s AND revision=1",(uid,)).fetchone()[0]
        assert saved["providers"][1]["credential"]["credential_id"]==str(old)


def test_foreign_instance_restriction_rejected_atomically(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    spec=fixture_spec()
    invalid=RegistrySpec(providers=spec.providers,profiles=spec.profiles,policies=spec.policies,
        restrictions=(PersonaRestriction(instance_id=other,workload="CONVERSATION",profile_ids=()),))
    with pytest.raises(PermissionDenied):
        call(dsn,replace_registry,operator(uid),replace_command(iid,invalid))
    assert call(dsn,read_registry,operator(uid),iid).revision==0


def test_synthetic_workload_probe_never_dispatches_disallowed_profile(dsn,monkeypatch):
    uid,iid=seed(dsn)
    spec=fixture_spec()
    primary,summary,coder=spec.profiles
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    model=FakeGateway("OK")
    builds=[]
    def factory(user,provider,profile,**kwargs):
        builds.append(profile.profile_id)
        return model
    monkeypatch.setattr("persona_agent.model_probe._build_gateway",factory)
    denied=call(dsn,plan_current_route,operator(uid),RouteRequest(instance_id=iid,
                workload="TOOL_DEVELOPMENT",context_chars=100,output_tokens=64))
    assert not denied.eligible
    with pytest.raises(PermissionDenied):
        call(dsn,probe_model,actor(uid),iid,workload=Workload.CONVERSATION)
    reply=call(dsn,probe_model,operator(uid),iid,workload=Workload.CONVERSATION)
    assert reply.outcome=="SUCCESS" and reply.profile_id==primary.profile_id
    assert builds==[primary.profile_id] and model.calls==[PROBE_MESSAGES]
    assert call(dsn,probe_model,operator(uid),iid,workload=Workload.MEMORY_EXTRACTION).outcome=="UNAVAILABLE"
    assert len(model.calls)==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        events=conn.execute("""SELECT event_type,payload FROM events WHERE user_id=%s
                               AND correlation_id=%s ORDER BY stream_sequence""",(uid,reply.probe_id)).fetchall()
        assert [x[0] for x in events]==["model.probe.started.v1","model.probe.finished.v1"]
        assert events[0][1]["registry_revision"]==1 and events[1][1]["outcome"]=="SUCCESS"
        assert "Synthetic connection check" not in repr(events)


def test_revoke_after_selection_before_probe_admission(dsn,monkeypatch):
    uid,iid=seed(dsn)
    spec=fixture_spec()
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    fake=FakeGateway()
    def revoke(user,provider,profile,**kwargs):
        data=spec.model_dump(mode="json")
        data["providers"][1]["enabled"]=False
        data["revoked_credentials"]=[str(spec.providers[1].credential.credential_id)]
        call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(data),1))
        return fake
    monkeypatch.setattr("persona_agent.model_probe._build_gateway",revoke)
    result=call(dsn,probe_model,operator(uid),iid,workload=Workload.TOOL_DEVELOPMENT)
    assert result.outcome=="STALE" and not fake.calls
    assert call(dsn,probe_model,operator(uid),iid,workload=Workload.TOOL_DEVELOPMENT).outcome=="UNAVAILABLE"


def test_operator_cli_no_secret_echo(dsn):
    from persona_agent.model_admin_cli import main
    uid,iid=seed(dsn)
    env={"PERSONA_MODEL_ADMIN_DSN":dsn,"PERSONA_MODEL_ADMIN_USER_ID":str(uid),
         "PERSONA_MODEL_ADMIN_INSTANCE_ID":str(iid)}
    cmd=replace_command(iid,fixture_spec())
    out,err=io.StringIO(),io.StringIO()
    assert main(["replace"],env=env,stdin=io.StringIO(cmd.model_dump_json()),stdout=out,stderr=err)==0
    assert json.loads(out.getvalue())["revision"]==1 and not err.getvalue()
    out,err=io.StringIO(),io.StringIO()
    assert main(["replace"],env=env,stdin=io.StringIO('{"api_key":"secret-value"}'),stdout=out,stderr=err)==2
    assert "secret-value" not in err.getvalue() and not out.getvalue()


def test_missing_credential_falls_back_only_before_dispatch(dsn,monkeypatch):
    from persona_agent.model_registry_contracts import RoutingPolicy,ModelProfile
    uid,iid=seed(dsn)
    spec=fixture_spec()
    local,cloud=spec.providers
    primary,summary,coder=spec.profiles
    backup=ModelProfile(profile_id=uuid4(),provider_id=local.provider_id,model="local-coder",
        capabilities=("TEXT",),allowed_workloads=("TOOL_DEVELOPMENT",))
    spec=RegistrySpec(providers=spec.providers,profiles=(*spec.profiles,backup),
        policies=(RoutingPolicy(workload="TOOL_DEVELOPMENT",mode="FALLBACK",
                                profile_ids=(coder.profile_id,backup.profile_id)),))
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    model=FakeGateway("OK")
    attempts=[]
    def factory(user,provider,profile,**kwargs):
        attempts.append(profile.profile_id)
        if provider.provider_id==cloud.provider_id:
            raise ModelUnavailable("credential unavailable")
        return model
    monkeypatch.setattr("persona_agent.model_probe._build_gateway",factory)
    result=call(dsn,probe_model,operator(uid),iid,workload=Workload.TOOL_DEVELOPMENT)
    assert result.outcome=="SUCCESS" and result.profile_id==backup.profile_id
    assert attempts==[coder.profile_id,backup.profile_id] and len(model.calls)==1
    class FailedCloud:
        def generate(self,messages):
            assert messages==PROBE_MESSAGES
            raise ModelUnavailable("transport failure")
    attempts.clear()
    def failed_factory(user,provider,profile,**kwargs):
        attempts.append(profile.profile_id)
        return FailedCloud() if profile.profile_id==coder.profile_id else model
    monkeypatch.setattr("persona_agent.model_probe._build_gateway",failed_factory)
    result=call(dsn,probe_model,operator(uid),iid,workload=Workload.TOOL_DEVELOPMENT)
    assert result.outcome=="FAILED" and result.profile_id==coder.profile_id
    assert attempts==[coder.profile_id] and len(model.calls)==1


def test_live_registered_ollama(dsn):
    """Opt-in disposable local smoke; no cloud credentials or private content."""
    import os
    from persona_agent.model_registry_contracts import ProviderConfig,ModelProfile,RoutingPolicy
    if os.environ.get("P35_F3A_LIVE_OLLAMA")!="1":
        pytest.skip("explicit registered Ollama smoke not enabled")
    uid,iid=seed(dsn)
    provider=ProviderConfig(provider_id=uuid4(),kind="OLLAMA",endpoint="http://127.0.0.1:11434")
    profile=ModelProfile(profile_id=uuid4(),provider_id=provider.provider_id,
        model=os.environ["P35_F3A_MODEL"],capabilities=("TEXT",),
        allowed_workloads=("CONVERSATION",),allowed_data=("SYNTHETIC",))
    spec=RegistrySpec(providers=(provider,),profiles=(profile,),
        policies=(RoutingPolicy(workload="CONVERSATION",mode="FIXED",profile_ids=(profile.profile_id,)),))
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    result=call(dsn,probe_model,operator(uid),iid,workload=Workload.CONVERSATION)
    assert result.outcome=="SUCCESS" and result.profile_id==profile.profile_id
    assert result.registry_revision==1 and result.duration_ms>=0

def test_historical_registry_fingerprint_and_optional_profile_revisions(dsn):
    import hashlib
    uid,iid=seed(dsn)
    spec=fixture_spec()
    cmd=replace_command(iid,spec)
    historical=cmd.model_dump(mode="json")
    for profile in historical["spec"]["profiles"]:
        assert "thinking" not in profile and "timeout_seconds" not in profile
    expected=hashlib.sha256(json.dumps(historical,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    first=call(dsn,replace_registry,operator(uid),cmd)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT request_sha256,spec FROM model_registry_revisions WHERE user_id=%s AND revision=1",
            (uid,)).fetchone()==(expected,historical["spec"])
    updated=spec.model_dump(mode="json")
    updated["profiles"][0].update(timeout_seconds=90,thinking="off")
    second=call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(updated),1))
    assert second.revision==2 and second.spec.profiles[0].thinking=="off"
    assert call(dsn,read_registry,operator(uid),iid).spec.profiles[0].timeout_seconds==90
    assert call(dsn,replace_registry,operator(uid),ReplaceRegistry.model_validate(historical))==first
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT spec FROM model_registry_revisions WHERE user_id=%s AND revision=1",
            (uid,)).fetchone()==(historical["spec"],)
