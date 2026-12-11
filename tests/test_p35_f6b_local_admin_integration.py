"""F6b adapters against existing owners over a real local application socket."""
import socket
from uuid import uuid4
import pytest
psycopg=pytest.importorskip("psycopg")

pytestmark=pytest.mark.skipif(not hasattr(socket,"SO_PEERCRED"),reason="Linux local IPC")

from persona_agent.local_admin_core import Inspector,UserAdmin,ConfigurationAdmin,SessionIssuer,ClientError
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.application_contracts import InspectionContent as C
from persona_agent.runtime import PermissionDenied,StaleSelection
from persona_agent.capability_policy import capability_id
from persona_agent.tool_contracts import TIME_TOOL
from persona_agent.local_transport import control
from test_p35_f6a_local_runtime import Running,local_dir
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_mvp07a_application import provision
from test_p35_f1_inspection import snapshot
from test_p35_f2a_developer_cli import credential
from test_p35_f5d_private_admin import saved_memory
from test_p35_f3a_model_contracts import fixture_spec
from test_phase0_operations import isolate_operation_queue


def issuer_env(dsn,uid,iid):
    return {"PERSONA_SESSION_ISSUER_DSN":dsn,"PERSONA_SESSION_ISSUER_USER_ID":str(uid),
            "PERSONA_SESSION_ISSUER_INSTANCE_ID":str(iid),"PERSONA_SESSION_ISSUER_PRINCIPAL_ID":str(uuid4())}


def config_env(dsn,uid,iid):
    return {"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
            "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(uuid4())}


def test_private_consent_issue_read_retract_and_withdraw(dsn,local_dir):
    uid,iid=seed(dsn)
    appcred=provision(dsn,uid,iid)
    meta=credential(dsn,uid,iid)
    source,saved=saved_memory(dsn,uid,iid,appcred.conversation_id)
    gateway=FakeGateway()
    runtime=Running(local_dir,AuthenticatedTextApplication(dsn,gateway))
    try:
        user=UserAdmin(local_dir,appcred.token)
        metadata=Inspector(dsn,meta.token,iid)
        before=snapshot(dsn,uid)
        assert metadata.read("instance")["instance_id"]==str(iid)
        page=metadata.read("memory")
        assert len(page["records"])==1
        assert "content" not in page["records"][0] and "value_text" not in page["records"][0]
        with pytest.raises(PermissionDenied):
            metadata.read("memory",private=True)
        assert user.read("health")["instance_id"]==str(iid)
        assert snapshot(dsn,uid)==before
        issuer=SessionIssuer(issuer_env(dsn,uid,iid))
        principal=uuid4()
        request=user.prepare_consent(str(principal),"OBSERVER","MEMORY",300)
        with pytest.raises(ClientError):
            user.consent()
        grant=user.consent(confirmed=True)
        assert grant["type"]=="inspection_consent"
        assert user.consent(confirmed=True)["grant_id"]==grant["grant_id"]
        with pytest.raises(PermissionDenied):
            issuer.issue_inspection(principal_id=str(uuid4()),role="OBSERVER",ttl_seconds=120,
                                    content_scope="MEMORY",grant_id=grant["grant_id"])
        private=issuer.issue_inspection(principal_id=str(principal),role="OBSERVER",ttl_seconds=120,
                                       content_scope="MEMORY",grant_id=grant["grant_id"])
        inspector=Inspector(dsn,private.token,iid)
        private_page=inspector.read("memory",private=True)
        assert private_page["access"]=="READ_PRIVATE"
        assert private_page["records"][0]["content"]["value_text"]=="tea"
        with pytest.raises(PermissionDenied):
            inspector.read("thoughts",private=True)
        # A private inspector never becomes a mutation actor.
        denied=UserAdmin(local_dir,private.token)
        denied.prepare("RETRACT_MEMORY",{"target_id":str(saved.memory_id),"expected_version":1})
        assert denied.pending.digest is None
        p=user.prepare("RETRACT_MEMORY",{"target_id":str(saved.memory_id),"expected_version":1})
        assert p["instance_id"]==str(iid) and p["generation"]==1
        assert "value_text" not in p["target"]
        assert user.receipt()["status"]=="PENDING"
        receipt=user.approve(confirmed=True)
        assert receipt["result_status"]=="RETRACTED" and not receipt["erasure_confirmed"]
        assert user.receipt()==receipt
        assert inspector.read("memory",private=True)["records"][0]["content"] is None
        assert user.revoke_consent(grant["grant_id"],confirmed=True)["type"]=="inspection_consent_revoked"
        with pytest.raises(PermissionDenied):
            inspector.read("memory",private=True)
        assert not gateway.calls
        assert control(local_dir,"status")["state"]=="RUNNING"
    finally:
        runtime.close()


def test_goal_and_capability_exact_controls_and_no_implicit_activation(dsn,local_dir):
    uid,iid=seed(dsn)
    appcred=provision(dsn,uid,iid)
    gateway=FakeGateway()
    runtime=Running(local_dir,AuthenticatedTextApplication(dsn,gateway))
    try:
        user=UserAdmin(local_dir,appcred.token)
        before=snapshot(dsn,uid)
        gid=uuid4()
        fields={"goal_id":str(gid),"title":"Read","desired_outcome":"Read more",
                "success_criterion":"Read one book","horizon":"SHORT"}
        p=user.prepare("CREATE_GOAL",fields)
        assert p["type"]=="goal_admin_preview"
        assert snapshot(dsn,uid)==before
        result=user.approve(confirmed=True)
        assert result["goal_id"]==str(gid)
        assert result["goal_version"]==1
        assert user.approve(confirmed=True)["replayed"]
        assert user.read("goal-detail",target=str(gid))["goal"]["title"]=="Read"
        user.discard()
        p=user.prepare("SET_STATUS",{"goal_id":str(gid),"expected_goal_version":1,"new_status":"PAUSED"})
        assert user.approve(confirmed=True)["goal_version"]==2
        user.discard()
        user.prepare("SET_STATUS",{"goal_id":str(gid),"expected_goal_version":1,"new_status":"ACTIVE"})
        assert user.approve(confirmed=True)["code"]=="CONFLICT"
        user.discard()
        cid=str(capability_id(TIME_TOOL))
        policy=user.read("target",target=cid,kind="CAPABILITY")["target"]
        assert policy["version"]==0 and policy["status"]=="ENABLED"
        user.prepare("DISABLE_CAPABILITY",{"target_id":cid,"expected_version":0})
        result=user.approve(confirmed=True)
        assert result["result_status"]=="DISABLED" and not result["execution_authorized"]
        assert user.read("target",target=cid,kind="CAPABILITY")["target"]["version"]==1
        assert snapshot(dsn,uid)[:2]==before[:2]
        assert not gateway.calls
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(uid,)).fetchone()==(0,)
            assert conn.execute("SELECT count(*) FROM conversation_turns WHERE user_id=%s",(uid,)).fetchone()==(0,)
    finally:
        runtime.close()


def test_configuration_preserves_frozen_spec_and_receipts_on_inactive_scope(dsn):
    uid,active,iid=seed(dsn,two=True)
    meta=credential(dsn,uid,iid)
    inspector=Inspector(dsn,meta.token,iid)
    config=ConfigurationAdmin(config_env(dsn,uid,iid))
    before=snapshot(dsn,uid)
    assert inspector.read("instance")["mode"]=="INACTIVE"
    assert config.read()["registry"]["revision"]==0
    assert config.scopes()["selection_changed"] is False
    spec=fixture_spec().model_dump(mode="json")
    preview=config.prepare("REPLACE_REGISTRY",spec,0)
    assert preview["expected_revision_matches"] and snapshot(dsn,uid)==before
    assert config.pending is not None
    frozen=config.pending.change
    spec.clear()
    assert config.pending.change==frozen
    with pytest.raises(ClientError):
        config.apply()
    result=config.apply(confirmed=True)
    assert result["owner_revision"]==1 and not result["execution_authorized"]
    assert config.receipt()==result
    assert config.apply(confirmed=True)["replayed"]
    assert inspector.read("models")["registry_revision"]==1
    config.discard()
    from persona_agent.budget_contracts import BudgetSpec
    from test_p35_f4b_budget_reservations import rule
    budget=BudgetSpec(rules=(rule(),)).model_dump(mode="json")
    assert config.prepare("REPLACE_BUDGETS",budget,0)["expected_revision_matches"]
    applied=config.apply(confirmed=True)
    assert applied["owner_revision"]==1 and config.receipt()==applied
    assert inspector.read("budgets")["budget_revision"]==1
    config.discard()
    stale=config.prepare("REPLACE_REGISTRY",frozen["command"]["spec"],0)
    assert stale["expected_revision_matches"] is False
    with pytest.raises(ClientError):
        config.apply(confirmed=True)
    assert inspector.read("instance")["mode"]=="INACTIVE"
    assert snapshot(dsn,uid)[:2]==before[:2]


def test_credential_issuer_is_separate_and_revocation_user_scoped(dsn,local_dir):
    uid,iid=seed(dsn)
    other_uid,other_iid=seed(dsn)
    before=snapshot(dsn,uid)
    with pytest.raises((KeyError,ClientError)):
        SessionIssuer(config_env(dsn,uid,iid))
    issuer=SessionIssuer(issuer_env(dsn,uid,iid))
    other=SessionIssuer(issuer_env(dsn,other_uid,other_iid))
    with pytest.raises(StaleSelection):
        issuer.issue_application(generation=2,ttl_seconds=120)
    cred=issuer.issue_application(generation=1,ttl_seconds=120)
    assert snapshot(dsn,uid)==before
    assert cred.token not in repr(cred)
    with pytest.raises(PermissionDenied):
        other.revoke("application",str(cred.session_id),confirmed=True)
    runtime=Running(local_dir,AuthenticatedTextApplication(dsn,FakeGateway()))
    try:
        user=UserAdmin(local_dir,cred.token)
        assert user.read("health")["instance_id"]==str(iid)
        with pytest.raises(ClientError):
            issuer.revoke("application",str(cred.session_id))
        assert not issuer.revoke("application",str(cred.session_id),confirmed=True)["replayed"]
        assert issuer.revoke("application",str(cred.session_id),confirmed=True)["replayed"]
        assert user.read("health")["code"]=="NOT_AUTHORIZED" and user.scope is None
        assert snapshot(dsn,uid)==before
    finally:
        runtime.close()


def test_collected_diagnostic_pages_and_live_refresh(dsn):
    from persona_agent.diagnostic_collection import collect_diagnostics
    from persona_agent.diagnostics import (
        DiagnosticBuffer,DiagnosticEvent,Severity,DiagnosticDomain,DiagnosticCode,
        DiagnosticOutcome,DiagnosticReason,
    )
    from test_p35_f1_inspection import operator
    uid,iid=seed(dsn)
    meta=credential(dsn,uid,iid)
    inspector=Inspector(dsn,meta.token,iid)
    buffer=DiagnosticBuffer()
    def collect(count):
        for _ in range(count):
            assert buffer.emit(DiagnosticEvent(uid,iid,uuid4(),Severity.INFO,
                DiagnosticDomain.CONVERSATION,DiagnosticCode.DECISION,
                DiagnosticOutcome.SUCCESS,DiagnosticReason.COMPLETED))
        result=call(dsn,collect_diagnostics,operator(uid),iid,buffer,limit=200)
        assert result.inserted==count
    collect(105)
    first=inspector.read("diagnostics")
    second=inspector.read("diagnostics",after=first["next_after"])
    third=inspector.read("diagnostics",after=second["next_after"])
    assert [len(p["records"]) for p in (first,second,third)]==[50,50,5]
    assert [p["has_more"] for p in (first,second,third)]==[True,True,False]
    assert [row["collection_sequence"] for p in (first,second,third)
            for row in p["records"]]==list(range(1,106))
    empty=inspector.read("diagnostics",after=third["next_after"])
    assert empty["records"]==[] and empty["next_after"]==105
    collect(2)
    recent=inspector.read("diagnostics",after=empty["next_after"])
    assert [row["collection_sequence"] for row in recent["records"]]==[106,107]
    assert recent["next_after"]==107 and not recent["has_more"]
