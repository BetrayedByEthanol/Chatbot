"""F5a exact approval, owner receipts and local-only administrative boundary."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import uuid4
import io
import json

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.admin_configuration import (
    CHANGE,LocalConfigurationAuthority,RegistryChange,BudgetChange,
    apply_configuration,preview_configuration,configuration_receipt,
    list_configuration_scopes,read_configuration,
)
from persona_agent.admin_cli import main
from persona_agent.budget_contracts import BudgetSpec
from persona_agent.model_registry_contracts import RegistrySpec
from persona_agent.model_registry import replace_registry
from persona_agent.inspection import InspectionAction,check_inspection_access
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from test_phase1_conversation import seed,call,actor
from test_p35_f1_inspection import snapshot
from test_p35_f2a_developer_cli import credential
from test_p35_f3a_model_registry import replace_command,operator
from test_p35_f3a_model_contracts import fixture_spec
from test_p35_f4b_budget_reservations import command,rule


def confirm(dsn,authority,change):
    return call(dsn,preview_configuration,authority,change)["approval_sha256"]


def apply(dsn,authority,change,digest=None):
    return call(dsn,apply_configuration,authority,change,
                confirmed_sha256=digest if digest is not None else confirm(dsn,authority,change))


def test_exact_preview_commit_replay_readback_and_inactive_scope(dsn):
    uid,active,iid=seed(dsn,two=True)
    foreign,other=seed(dsn)
    authority=LocalConfigurationAuthority(uid,iid,uuid4())
    before=snapshot(dsn,uid)
    scopes=call(dsn,list_configuration_scopes,authority)
    assert {r["instance_id"] for r in scopes["records"]}=={active,iid}
    assert not scopes["selection_changed"]
    assert call(dsn,read_configuration,authority)["registry"]["revision"]==0
    change=RegistryChange(action="REPLACE_REGISTRY",command=replace_command(iid,fixture_spec()))
    digest=confirm(dsn,authority,change)
    assert snapshot(dsn,uid)==before
    with pytest.raises(PermissionDenied):
        apply(dsn,authority,change,"0"*64)
    with pytest.raises(PermissionDenied):
        apply(dsn,replace(authority,principal_id=uuid4()),change,digest)
    with pytest.raises(PermissionDenied):
        apply(dsn,replace(authority,user_id=foreign),change,digest)
    altered=change.model_copy(update={"command":change.command.model_copy(update={"spec":RegistrySpec()})})
    with pytest.raises(PermissionDenied):
        apply(dsn,authority,altered,digest)
    result=apply(dsn,authority,change,digest)
    assert result.owner_revision==1 and result.current_revision==1
    assert result.principal_id==authority.principal_id and not result.execution_authorized
    assert apply(dsn,authority,change,digest).replayed
    assert call(dsn,configuration_receipt,authority,result.request_id)==result
    with pytest.raises(IdempotencyConflict):
        apply(dsn,authority,altered)
    with pytest.raises(VersionConflict):
        apply(dsn,authority,RegistryChange(action="REPLACE_REGISTRY",
                    command=replace_command(iid,RegistrySpec())))
    newer=RegistryChange(action="REPLACE_REGISTRY",
                         command=replace_command(iid,fixture_spec(),1))
    # Preserve the current registry's credential identity when replacing.
    newer=newer.model_copy(update={"command":newer.command.model_copy(update={"spec":change.command.spec})})
    assert apply(dsn,authority,newer).owner_revision==2
    replay=apply(dsn,authority,change,digest)
    assert replay.owner_revision==1 and replay.current_revision==2 and replay.replayed
    after=snapshot(dsn,uid)
    assert before[:2]==after[:2] and before[3:]==after[3:]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM admin_configuration_receipts a
            JOIN model_registry_revisions r ON r.event_id=a.owner_event_id
            JOIN outbox o ON o.event_id=a.owner_event_id WHERE a.user_id=%s""",(uid,)).fetchone()==(2,)


def test_no_inspection_upgrade_and_no_relabeling_direct_receipt(dsn):
    uid,iid=seed(dsn)
    authority=LocalConfigurationAuthority(uid,iid,uuid4())
    change=RegistryChange(action="REPLACE_REGISTRY",command=replace_command(iid,fixture_spec()))
    token=credential(dsn,uid,iid)
    with pytest.raises(PermissionDenied):
        call(dsn,check_inspection_access,token.token,iid,InspectionAction.ADMIN_MUTATION)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_configuration,token,change)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_configuration,actor(uid),change)
    call(dsn,replace_registry,operator(uid),change.command)
    with pytest.raises(IdempotencyConflict):
        apply(dsn,authority,change)
    with pytest.raises(PermissionDenied):
        call(dsn,configuration_receipt,authority,change.command.request_id)


def test_budget_owner_validation_and_atomic_receipt_failure(dsn,monkeypatch):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    authority=LocalConfigurationAuthority(uid,iid,uuid4())
    invalid=BudgetChange(action="REPLACE_BUDGETS",
        command=command(iid,rule(scope="INSTANCE",target_id=other)))
    with pytest.raises(PermissionDenied):
        apply(dsn,authority,invalid)
    change=BudgetChange(action="REPLACE_BUDGETS",command=command(iid,rule()))
    digest=confirm(dsn,authority,change)
    def failed(*args,**kwargs):
        raise RuntimeError("synthetic receipt projection failure")
    with monkeypatch.context() as m:
        m.setattr("persona_agent.admin_configuration._receipt",failed)
        with pytest.raises(RuntimeError):
            apply(dsn,authority,change,digest)
    assert call(dsn,read_configuration,authority)["budgets"]["revision"]==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM admin_configuration_receipts WHERE user_id=%s",(uid,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM events WHERE user_id=%s AND correlation_id=%s",
                            (uid,change.command.request_id)).fetchone()==(0,)
    result=apply(dsn,authority,change,digest)
    assert result.owner_revision==1
    assert apply(dsn,authority,change,digest).replayed


def test_competing_exact_approvals_do_not_duplicate_owner_mutation(dsn):
    uid,iid=seed(dsn)
    authority=LocalConfigurationAuthority(uid,iid,uuid4())
    change=BudgetChange(action="REPLACE_BUDGETS",command=command(iid,rule()))
    digest=confirm(dsn,authority,change)
    barrier=Barrier(2)
    def submit():
        barrier.wait(timeout=10)
        return apply(dsn,authority,change,digest)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(submit) for _ in range(2)]
        results=[f.result(timeout=30) for f in futures]
    assert sorted(r.replayed for r in results)==[False,True]
    assert {r.owner_event_id for r in results}=={results[0].owner_event_id}


def test_cli_preview_apply_receipt_and_redacted_errors(dsn):
    uid,iid=seed(dsn)
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(uuid4())}
    change=BudgetChange(action="REPLACE_BUDGETS",command=command(iid,rule()))
    def cli(*args,raw=""):
        out,err=io.StringIO(),io.StringIO()
        code=main(list(args),env=env,stdin=io.StringIO(raw),stdout=out,stderr=err)
        return code,out.getvalue(),err.getvalue()
    code,out,err=cli("preview",raw=change.model_dump_json())
    assert code==0 and not err
    preview=json.loads(out)
    assert preview["scope"]=="USER_WIDE" and preview["expected_revision_matches"]
    assert cli("apply","--confirm","0"*64,raw=change.model_dump_json())[0]==3
    code,out,err=cli("apply","--confirm",preview["approval_sha256"],raw=change.model_dump_json())
    assert code==0 and not err and json.loads(out)["owner_revision"]==1
    code,out,err=cli("receipt","--request",str(change.command.request_id))
    assert code==0 and not err and json.loads(out)["current_revision"]==1
    code,out,err=cli("preview",raw='{"action":"REPLACE_BUDGETS","api_key":"secret-marker"}')
    assert code==2 and not out and "secret-marker" not in err

def test_old_configuration_approval_digest_replays_after_profile_extension(dsn):
    import hashlib
    uid,iid=seed(dsn)
    authority=LocalConfigurationAuthority(uid,iid,uuid4())
    change=RegistryChange(action="REPLACE_REGISTRY",command=replace_command(iid,fixture_spec()))
    data=change.model_dump(mode="json")
    for profile in data["command"]["spec"]["profiles"]:
        assert "timeout_seconds" not in profile and "thinking" not in profile
    envelope={"version":1,"user_id":str(uid),"instance_id":str(iid),
              "principal_id":str(authority.principal_id),"change":data}
    digest=hashlib.sha256(json.dumps(envelope,sort_keys=True,separators=(",",":"),
                                      allow_nan=False).encode()).hexdigest()
    assert confirm(dsn,authority,change)==digest
    assert apply(dsn,authority,change,digest).owner_revision==1
    assert apply(dsn,authority,CHANGE.validate_python(data),digest).replayed
    data["command"]["spec"]["profiles"][0]["thinking"]="off"
    with pytest.raises(PermissionDenied):
        apply(dsn,authority,CHANGE.validate_python(data),digest)
