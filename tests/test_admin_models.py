"""ADM-2B: real owner transactions, isolated credential backend and fake transport."""
import hashlib
from uuid import UUID, uuid4

import pytest
psycopg = pytest.importorskip("psycopg")

from fastapi.testclient import TestClient
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.admin_credentials import CredentialAdmin, PreviewRequest, ApplyRequest
from persona_agent.admin_http import create_admin_api, PREFIX
from persona_agent.admin_model_contracts import EditRequest, EditApproval, RouteInput
from persona_agent.admin_runtime import RuntimeController
from persona_agent.model_registry import read_registry, replace_registry
from persona_agent.model_registry_contracts import RegistrySpec, CredentialRef, DataClass
from persona_agent.runtime import VersionConflict
from credential_fixture import MemoryCredentials
from test_p35_f3a_model_contracts import fixture_spec
from test_p35_f3a_model_registry import operator, replace_command
from test_phase1_conversation import seed, call
from test_phase1_model_gateway import FakeHTTPResponse
from test_p35_f3b_runtime_routing import dispatch_rows
from test_mvp07a_application import provision
from test_p35_f2a_developer_cli import credential

BASE = "http://127.0.0.1:8765"
CONFIG = "c" * 43
OPERATOR = "o" * 43
PATH = PREFIX + "/models"


@pytest.fixture
def configured(dsn, tmp_path):
    uid, iid = seed(dsn)
    backend = MemoryCredentials()
    credentials = CredentialAdmin(dsn=dsn, authority=LocalConfigurationAuthority(uid, iid, uuid4()), backend=backend)
    controller = RuntimeController(tmp_path / "runtime", env={})
    app = create_admin_api(dsn=dsn, directory=controller.directory, instance_id=iid,
        runtime_controller=controller, operator_digest=hashlib.sha256(OPERATOR.encode()).digest(),
        credential_admin=credentials, configuration_digest=hashlib.sha256(CONFIG.encode()).digest())
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        yield uid, iid, backend, credentials, client


def login(client, kind, value):
    return client.post(PREFIX + "/session", json={"kind": kind, "credential": value})


def preview(client, revision, edit):
    response = client.post(PATH + "/preview", json={"expected_revision": revision, "edit": edit})
    assert response.status_code == 200, response.text
    return response.json()


def commit(client, p):
    response = client.post(PATH + "/apply", json={**p, "confirmed": True})
    assert response.status_code == 200, response.text
    return response.json()


def test_http_registry_authority_revision_receipt_and_removal(dsn, configured):
    uid, iid, backend, admin, client = configured
    assert client.get(PATH).status_code == 401
    assert login(client, "operator", OPERATOR).status_code == 200
    assert client.get(PATH).status_code == 403
    assert login(client, "inspection", credential(dsn, uid, iid).token).status_code == 200
    assert client.get(PATH).status_code == 403
    assert login(client, "application", provision(dsn, uid, iid).token).status_code == 200
    assert client.get(PATH).status_code == 403
    assert login(client, "configuration", CONFIG).status_code == 200
    assert client.get(PATH).json()["revision"] == "0"
    assert client.get(PATH+"/scopes").json()["audit_instance_id"] == str(iid)
    pid = str(uuid4())
    edit = {"action":"UPSERT_PROVIDER", "provider_id":pid, "kind":"OLLAMA",
            "endpoint":"http://127.0.0.1:11434", "enabled":True, "timeout_seconds":25}
    p = preview(client, "0", edit)
    assert client.post(PATH+"/apply",json={**p,"confirmed":False}).status_code == 403
    assert client.post(PATH+"/apply",json={**p,"confirmed":1}).status_code == 422
    tampered = {**p, "plan":{**p["plan"], "edit":{**edit,"timeout_seconds":30}}, "confirmed":True}
    assert client.post(PATH+"/apply",json=tampered).status_code == 403
    assert client.post(PATH+"/apply",json={**p,"confirmed":True},headers={"Origin":"http://evil.test"}).status_code == 403
    assert login(client, "configuration", CONFIG).status_code == 200
    assert client.post(PATH+"/apply",json={**p,"confirmed":True}).status_code == 403
    p = preview(client, "0", edit)
    stale = preview(client, "0", {**edit, "provider_id":str(uuid4())})
    receipt = commit(client,p)
    assert receipt["owner_revision"] == 1
    assert commit(client,p)["replayed"] is True
    assert client.post(PATH+"/receipt",json=p).json()["owner_event_id"] == receipt["owner_event_id"]
    assert client.post(PATH+"/apply",json={**stale,"confirmed":True}).status_code == 409
    assert client.post(PATH+"/preview",json={"expected_revision":"1","edit":{**edit,"endpoint":"https://evil.invalid"}}).status_code == 422
    profile = fixture_spec().profiles[0].model_copy(update={"provider_id":UUID(pid)})
    # Validate through JSON, including UUID values converted to strings.
    value = profile.model_dump(mode="json")
    result = commit(client,preview(client,"1",{"action":"UPSERT_PROFILE","profile":value}))
    assert result["owner_revision"] == 2
    assert client.post(PATH+"/preview",json={"expected_revision":"2","edit":{"action":"REMOVE_PROVIDER","provider_id":pid}}).status_code == 422
    commit(client,preview(client,"2",{"action":"REMOVE_PROFILE","profile_id":str(profile.profile_id)}))
    commit(client,preview(client,"3",{"action":"REMOVE_PROVIDER","provider_id":pid}))
    assert not client.get(PATH).json()["spec"]["providers"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM model_registry_revisions WHERE user_id=%s",(uid,)).fetchone() == (4,)


def test_cloud_provider_provision_then_enable(dsn, configured):
    uid,iid,backend,admin,client=configured
    assert login(client,"configuration",CONFIG).status_code==200
    edit={"action":"UPSERT_PROVIDER","provider_id":str(uuid4()),"kind":"OPENAI",
          "endpoint":"https://api.openai.com/v1","enabled":False,"timeout_seconds":25}
    p=preview(client,"0",edit)
    cid=p["plan"]["new_credential_id"]
    assert cid
    commit(client,p)
    assert not backend.items
    enable=preview(client,"1",{**edit,"enabled":True})
    assert client.post(PATH+"/apply",json={**enable,"confirmed":True}).status_code==422
    plan=admin.prepare(PreviewRequest(credential_id=cid,action="ROTATE",expected_revision="1"))
    result=admin.apply(ApplyRequest(plan=plan,preview_binding="0"*64,confirmed=True,secret="synthetic-key"))
    assert result.outcome=="COMMITTED"
    assert client.post(PATH+"/apply",json={**enable,"confirmed":True}).status_code==409
    commit(client,preview(client,"2",{**edit,"enabled":True}))
    current=call(dsn,read_registry,operator(uid),iid)
    assert current.spec.providers[0].enabled
    assert current.spec.providers[0].credential.credential_id==plan.replacement_id
    assert str(cid) in [str(x) for x in current.spec.revoked_credentials]
    assert "synthetic-key" not in client.get(PATH).text


def test_route_and_one_use_probe_are_revision_scoped(dsn, configured, monkeypatch):
    uid,iid,backend,admin,client=configured
    spec=fixture_spec()
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    assert login(client,"configuration",CONFIG).status_code==200
    primary,summary,cloud=spec.profiles
    body={"expected_revision":"1","instance_id":str(iid),"workload":"CONVERSATION",
          "capability":"TEXT","data_class":"PRIVATE","context_chars":64,"output_tokens":128}
    route=client.post(PATH+"/route",json=body).json()
    assert [r["profile_id"] for r in route["candidates"] if r["reason"]=="ELIGIBLE"]==[str(primary.profile_id)]
    summary_route=client.post(PATH+"/route",json={**body,"workload":"LONG_SUMMARY"}).json()
    assert [r["profile_id"] for r in summary_route["candidates"] if r["reason"]=="ELIGIBLE"]==[str(summary.profile_id)]
    assert client.post(PATH+"/route",json={**body,"workload":"TOOL_DEVELOPMENT"}).json()["reason"]=="DATA_DENIED"
    foreign,other=seed(dsn)
    assert client.post(PATH+"/route",json={**body,"instance_id":str(other)}).status_code==403
    restriction={"action":"UPSERT_RESTRICTION","restriction":{"instance_id":str(other),
        "workload":"CONVERSATION","profile_ids":[]}}
    assert client.post(PATH+"/preview",json={"expected_revision":"1","edit":restriction}).status_code==403
    seen=[]
    def transport(req,timeout):
        seen.append((req.full_url,timeout))
        return FakeHTTPResponse(b'{"message":{"content":"OK"},"done_reason":"stop"}')
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    def probe(profile,structured=False,revision="1"):
        response=client.post(PATH+"/probes/preview",json={"instance_id":str(iid),
            "expected_revision":revision,"profile_id":str(profile.profile_id),"structured":structured})
        assert response.status_code==200,response.text
        return response.json()
    p=probe(primary)
    assert not seen
    assert client.post(PATH+"/probes/run",json={**p,"confirmed":False}).status_code==403
    assert client.post(PATH+"/probes/run",json={**p,"confirmed":True,"prompt":"private"}).status_code==422
    response=client.post(PATH+"/probes/run",json={**p,"confirmed":True})
    assert response.status_code==200,response.text
    assert response.json()["outcome"]=="SUCCESS" and response.json()["reason"]=="COMPLETED"
    assert len(seen)==1 and seen[0][1]<=15
    assert client.post(PATH+"/probes/run",json={**p,"confirmed":True}).status_code==409
    p2=probe(summary,True)
    result=client.post(PATH+"/probes/run",json={**p2,"confirmed":True}).json()
    assert result["outcome"]=="UNAVAILABLE" and result["reason"]=="CAPABILITY_MISSING"
    assert len(seen)==1
    p3=probe(primary)
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec,1))
    result=client.post(PATH+"/probes/run",json={**p3,"confirmed":True}).json()
    assert result["outcome"]=="STALE" and result["reason"]=="STALE_REGISTRY"
    assert len(seen)==1
    assert client.post(PATH+"/route",json=body).status_code==409
    rows=dispatch_rows(dsn,uid,iid)
    assert len(rows)==1 and rows[0]["registry_revision"]==1 and rows[0]["data_class"]=="SYNTHETIC"


def test_probe_timeout_report_does_not_retry(dsn, configured, monkeypatch):
    uid,iid,backend,admin,client=configured
    spec=fixture_spec()
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    assert login(client,"configuration",CONFIG).status_code==200
    seen=[]
    def transport(req,timeout):
        seen.append(req.full_url)
        raise TimeoutError("private transport detail")
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    p=client.post(PATH+"/probes/preview",json={"instance_id":str(iid),"expected_revision":"1",
        "profile_id":str(spec.profiles[0].profile_id)}).json()
    response=client.post(PATH+"/probes/run",json={**p,"confirmed":True})
    assert response.status_code==200,response.text
    assert response.json()["outcome"]=="FAILED" and response.json()["reason"]=="TIMEOUT"
    assert "private transport detail" not in response.text
    assert len(seen)==1
    assert client.post(PATH+"/probes/run",json={**p,"confirmed":True}).status_code==409
    assert len(seen)==1


def test_workload_probe_uses_configured_local_order_and_denies_no_candidate(dsn, configured, monkeypatch):
    uid,iid,backend,admin,client=configured
    spec=fixture_spec()
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    assert login(client,"configuration",CONFIG).status_code==200
    primary,summary,cloud=spec.profiles
    seen=[]
    def transport(req,timeout):
        import json
        body=json.loads(req.data)
        seen.append(body["model"])
        return FakeHTTPResponse(b'{"message":{"content":"OK"},"done_reason":"stop"}')
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    def run(workload,revision):
        p=client.post(PATH+"/probes/preview",json={"instance_id":str(iid),
            "expected_revision":revision,"workload":workload})
        assert p.status_code==200,p.text
        result=client.post(PATH+"/probes/run",json={**p.json(),"confirmed":True})
        assert result.status_code==200,result.text
        return result.json()
    assert run("CONVERSATION","1")["profile_id"]==str(primary.profile_id)
    assert run("LONG_SUMMARY","1")["profile_id"]==str(summary.profile_id)
    assert seen==[primary.model,summary.model]
    changed=preview(client,"1",{"action":"UPSERT_PROFILE","profile":{
        **primary.model_dump(mode="json"),"enabled":False}})
    commit(client,changed)
    assert run("CONVERSATION","2")["outcome"]=="UNAVAILABLE"
    assert seen==[primary.model,summary.model]
    # The historical dispatch records retain the original registry identities.
    rows=dispatch_rows(dsn,uid,iid)
    assert [(r["profile_id"],r["registry_revision"]) for r in rows]==[
        (primary.profile_id,1),(summary.profile_id,1)]

def test_local_model_configuration_without_keyring(dsn,tmp_path,monkeypatch):
    from persona_agent.credential_backend import CredentialUnavailable
    uid,iid=seed(dsn)
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(uuid4())}
    with pytest.raises(CredentialUnavailable):
        CredentialAdmin.from_env(env)
    admin=CredentialAdmin.from_env(env,local_models_only=True)
    controller=RuntimeController(tmp_path/"runtime",env={})
    app=create_admin_api(dsn=dsn,directory=controller.directory,instance_id=iid,
        runtime_controller=controller,operator_digest=hashlib.sha256(OPERATOR.encode()).digest(),
        credential_admin=admin,configuration_digest=hashlib.sha256(CONFIG.encode()).digest())
    with TestClient(app,base_url=BASE,headers={"Origin":BASE}) as client:
        assert login(client,"operator",OPERATOR).status_code==200
        assert client.get(PATH).status_code==403
        assert login(client,"configuration",CONFIG).status_code==200
        local={"action":"UPSERT_PROVIDER","provider_id":str(uuid4()),"kind":"OLLAMA",
               "endpoint":"http://127.0.0.1:11434","enabled":True,"timeout_seconds":90}
        assert commit(client,preview(client,"0",local))["owner_revision"]==1
        cloud={"action":"UPSERT_PROVIDER","provider_id":str(uuid4()),"kind":"OPENAI",
               "endpoint":"https://api.openai.com/v1","enabled":False,"timeout_seconds":25}
        p=preview(client,"1",cloud)
        cid=p["plan"]["new_credential_id"]
        commit(client,p)
        assert client.post(PREFIX+"/credentials/check",json={"credential_id":cid}).json()["availability"]=="UNAVAILABLE"
        assert client.post(PREFIX+"/credentials/preview",json={"credential_id":cid,
            "action":"ROTATE","expected_revision":"2"}).status_code==422
        enable=preview(client,"2",{**cloud,"enabled":True})
        assert client.post(PATH+"/apply",json={**enable,"confirmed":True}).status_code==422
        assert client.get(PATH).json()["revision"]=="2"

def test_model_discovery_and_running_settings_authority(dsn,configured,monkeypatch):
    uid,iid,backend,admin,client=configured
    calls=[]
    def stub(req,*,timeout):
        calls.append(req.full_url)
        return FakeHTTPResponse(b'{"models":[{"name":"qwen3.5:9b","size":6600000000}]}')
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",stub)
    endpoint={"endpoint":"http://127.0.0.1:11434"}
    assert client.post(PATH+"/installed",json=endpoint).status_code==401
    assert login(client,"operator",OPERATOR).status_code==200
    assert client.post(PATH+"/installed",json=endpoint).status_code==403
    assert client.get(PATH+"/runtime").status_code==403
    assert not calls
    assert login(client,"configuration",CONFIG).status_code==200
    # The existing query prohibition and same-origin JSON boundary remain.
    rejected=client.post(PATH+"/installed",params=endpoint,json=endpoint)
    assert rejected.status_code==400 and rejected.json()=={"detail":"QUERY_NOT_SUPPORTED"}
    assert client.post(PATH+"/installed",json=endpoint,headers={"Origin":"http://remote.invalid"}).status_code==403
    assert client.post(PATH+"/installed",json={"endpoint":"http://remote.invalid"}).status_code==422
    assert client.post(PATH+"/installed",json={**endpoint,"extra":"unexpected"}).status_code==422
    assert not calls
    response=client.post(PATH+"/installed",json=endpoint)
    assert response.status_code==200
    value=response.json()
    assert value["status"]=="AVAILABLE"
    assert value["models"]==[{"model":"qwen3.5:9b","size_bytes":6600000000}]
    ipv6=client.post(PATH+"/installed",json={"endpoint":"http://[::1]:11434"})
    assert ipv6.status_code==200 and ipv6.json()["endpoint"]=="http://[::1]:11434"
    assert calls==["http://127.0.0.1:11434/api/tags","http://[::1]:11434/api/tags"]
    assert client.get(PATH+"/runtime").json()["state"]=="UNAVAILABLE"
    assert client.get(PATH).json()["revision"]=="0"


def test_http_profile_overrides_and_fixed_assignment_commit(dsn,configured):
    uid,iid,backend,admin,client=configured
    assert login(client,"configuration",CONFIG).status_code==200
    pid=str(uuid4())
    provider={"action":"UPSERT_PROVIDER","provider_id":pid,"kind":"OLLAMA",
        "endpoint":"http://127.0.0.1:11434","enabled":True,"timeout_seconds":25}
    commit(client,preview(client,"0",provider))
    profile=fixture_spec().profiles[0].model_dump(mode="json")
    profile.update(provider_id=pid,model="qwen3.5:9b",timeout_seconds=90,thinking="off")
    edit={"action":"UPSERT_PROFILE","profile":profile}
    p=preview(client,"1",edit)
    tampered={**p,"plan":{**p["plan"],"edit":{**edit,"profile":{**profile,"thinking":"on"}}},"confirmed":True}
    assert client.post(PATH+"/apply",json=tampered).status_code==403
    assert commit(client,p)["owner_revision"]==2
    policy={"action":"UPSERT_POLICY","policy":{"workload":"CONVERSATION","mode":"FIXED",
        "profile_ids":[profile["profile_id"]]}}
    assert commit(client,preview(client,"2",policy))["owner_revision"]==3
    saved=client.get(PATH).json()["spec"]
    assert saved["profiles"][0]["timeout_seconds"]==90 and saved["profiles"][0]["thinking"]=="off"
    assert saved["policies"]==[policy["policy"]]


def test_unified_session_and_direct_assignment(dsn,tmp_path):
    uid,iid=seed(dsn)
    backend=MemoryCredentials()
    principal=uuid4()
    admin=CredentialAdmin(dsn=dsn,authority=LocalConfigurationAuthority(uid,iid,principal),backend=backend)
    runtime=RuntimeController(tmp_path/"runtime",env={})
    app_token=provision(dsn,uid,iid)
    ins=credential(dsn,uid,iid)
    issuance=[]
    def issue(ttl):
        issuance.append(ttl)
        return {"application":app_token.token,"inspection":ins.token}
    api=create_admin_api(dsn=dsn,directory=runtime.directory,instance_id=iid,
        runtime_controller=runtime,operator_digest=hashlib.sha256(OPERATOR.encode()).digest(),
        credential_admin=admin,configuration_digest=hashlib.sha256(CONFIG.encode()).digest(),
        unified_issuer=issue)
    with TestClient(api,base_url=BASE,headers={"Origin":BASE}) as client:
        assert client.get(PREFIX+"/admin-mode").json()=={"unified":True}
        assert login(client,"operator",OPERATOR).status_code==403
        assert login(client,"admin",CONFIG).status_code==403
        assert not issuance
        logged=login(client,"admin",OPERATOR)
        assert logged.status_code==200 and logged.json()=={"kind":"admin","instance_id":str(iid)}
        assert issuance==[28800]
        assert all(t not in logged.text for t in (app_token.token,ins.token,OPERATOR))
        assert client.get(PREFIX+"/runtime/status").status_code==200
        assert client.get(PREFIX+"/instances/"+str(iid)).status_code==200
        assert client.get(PATH).json()["revision"]=="0"
        foreign,other=seed(dsn)
        assert client.get(PREFIX+"/instances/"+str(other)).status_code==403
        value={"action":"ASSIGN_LOCAL_MODEL","workload":"CONVERSATION","provider_id":str(uuid4()),
               "profile_id":str(uuid4()),"endpoint":"http://127.0.0.1:11434","model":"qwen3.5:9b",
               "timeout_seconds":90,"thinking":"off","structured":True}
        p=preview(client,"0",value)
        assert client.get(PATH).json()["revision"]=="0"
        assert commit(client,p)["owner_revision"]==1
        spec=client.get(PATH).json()["spec"]
        assert len(spec["providers"])==len(spec["profiles"])==len(spec["policies"])==1
        assert spec["profiles"][0]["model"]=="qwen3.5:9b"
        assert client.get(PREFIX+"/session").json()["kind"]=="admin"
        assert client.post(PREFIX+"/logout",json={}).status_code==204
        assert client.get(PATH).status_code==401
        assert client.get(PREFIX+"/runtime/status").status_code==401
