"""Existing P0 quarantine, scoped trusted operator settlement and replay."""
from dataclasses import replace
from uuid import uuid4,UUID

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.operator_reconciliation import (
    ReconcileChange,list_unknown,preview_reconciliation,apply_reconciliation,read_reconciliation_receipt,
)
from persona_agent.local_admin_core import ReconciliationAdmin,ClientError
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.operation_contracts import EffectClass,StaleOperation
from persona_agent.operation_control import mark_external_dispatched,complete_operation
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from persona_agent.lifecycle import switch_persona,SwitchPersonaCommand
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_phase0_operations import isolate_operation_queue,pool,cmd,enqueue,claim,operation,resources,platform
from test_mvp07a_application import provision,invoke
from test_p35_f5c1_operational_admin import change,preview,approve
from test_p35_f1_inspection import snapshot
from test_p35_f6b_local_admin_integration import config_env


@pytest.mark.parametrize("outcome,status",[("CONFIRMED","COMPLETED"),("FAILED","FAILED")])
def test_trusted_operator_exact_reconciliation_retains_scope_and_releases_only_after_evidence(dsn,outcome,status):
    uid,iid,other=seed(dsn,two=True)
    env=config_env(dsn,uid,iid)
    admin=ReconciliationAdmin(env)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    key=pool(dsn,capacity=1)
    ext=cmd(iid,key,effect=EffectClass.EXTERNAL)
    enqueue(dsn,uid,ext)
    lease=claim(dsn)
    call(dsn,mark_external_dispatched,lease)
    current=invoke(app,cred,"operational_admin_read",kind="OPERATION",target_id=str(ext.operation_id))["target"]
    unknown=approve(app,cred,preview(app,cred,change("CANCEL_OPERATION",ext.operation_id,current["version"])))
    assert unknown["result_status"]=="OUTCOME_UNKNOWN" and resources(dsn,key)==1
    assert invoke(app,cred,"operator_reconciliation_apply",operation_id=str(ext.operation_id))["code"]=="INVALID_REQUEST"
    # Historical reconciliation must not activate a persona or use a stale
    # generation as execution authority.
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(expected_instance_id=iid,
        target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
    before=snapshot(dsn,uid)
    records=admin.list()
    assert [r["operation_id"] for r in records["records"]]==[str(ext.operation_id)]
    assert records["next_after"] is None
    auth=admin.authority
    evidence=uuid4()
    p=admin.prepare(str(ext.operation_id),unknown["result_version"],outcome,str(evidence))
    assert p["eligible"] and p["expected_version_matches"]
    assert snapshot(dsn,uid)==before and resources(dsn,key)==1
    frozen=ReconcileChange.model_validate(p["change"])
    with pytest.raises(ClientError):
        admin.apply()
    with pytest.raises(PermissionDenied):
        call(dsn,apply_reconciliation,auth,frozen,confirmed_sha256="0"*64)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_reconciliation,replace(auth,instance_id=other),frozen)
    wrong_principal=replace(auth,principal_id=uuid4())
    with pytest.raises(PermissionDenied):
        call(dsn,apply_reconciliation,wrong_principal,frozen,confirmed_sha256=p["approval_sha256"])
    stale=frozen.model_copy(update={"expected_version":frozen.expected_version-1})
    stale_preview=call(dsn,preview_reconciliation,auth,stale)
    with pytest.raises(VersionConflict):
        call(dsn,apply_reconciliation,auth,stale,confirmed_sha256=stale_preview["approval_sha256"])
    assert resources(dsn,key)==1 and operation(dsn,ext.operation_id)[0]=="OUTCOME_UNKNOWN"
    receipt=admin.apply(confirmed=True)
    assert receipt["result_status"]==status and receipt["evidence_id"]==str(evidence)
    assert not receipt["execution_authorized"] and not receipt["selection_changed"]
    assert admin.receipt()==receipt
    assert admin.apply(confirmed=True)["replayed"]
    with pytest.raises(PermissionDenied):
        call(dsn,read_reconciliation_receipt,wrong_principal,frozen.request_id)
    changed=frozen.model_copy(update={"evidence_id":uuid4()})
    changed_preview=call(dsn,preview_reconciliation,auth,changed)
    with pytest.raises(IdempotencyConflict):
        call(dsn,apply_reconciliation,auth,changed,confirmed_sha256=changed_preview["approval_sha256"])
    assert operation(dsn,ext.operation_id)[0]==status and resources(dsn,key)==0
    assert admin.list()["records"]==[]
    with pytest.raises(StaleOperation):
        call(dsn,complete_operation,lease,result_ref="obsolete")
    assert snapshot(dsn,uid)[0]==before[0]
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute("""SELECT event_type,source_id,trust_level,payload FROM events JOIN outbox USING(event_id)
                           WHERE event_id=%s""",(receipt["event_id"],)).fetchone()
        assert row[:3]==("operation.reconciled.v1",f"operator-reconciliation:{auth.principal_id}","TRUSTED_PLATFORM")
        assert row[3]["evidence_ref"]==f"provider-evidence:{evidence}"
        assert row[3]["evidence_semantics"]=="OPERATOR_ATTESTED"
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM operator_reconciliation_receipts WHERE operation_id=%s",(ext.operation_id,))


def test_reconciliation_page_is_scoped_and_versioned(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    key=pool(dsn,capacity=4)
    ids=[]
    for owner,instance in ((uid,iid),(uid,iid),(foreign,other)):
        cred=provision(dsn,owner,instance)
        ext=cmd(instance,key,effect=EffectClass.EXTERNAL)
        enqueue(dsn,owner,ext)
        lease=claim(dsn)
        assert lease.operation_id==ext.operation_id
        call(dsn,mark_external_dispatched,lease)
        version=invoke(app,cred,"operational_admin_read",kind="OPERATION",target_id=str(ext.operation_id))["target"]["version"]
        assert approve(app,cred,preview(app,cred,change("CANCEL_OPERATION",ext.operation_id,version)))["result_status"]=="OUTCOME_UNKNOWN"
        if owner==uid:
            ids.append(str(ext.operation_id))
    first=call(dsn,list_unknown,auth,limit=1)
    second=call(dsn,list_unknown,auth,limit=1,after=UUID(first["next_after"]))
    assert [first["records"][0]["operation_id"],second["records"][0]["operation_id"]]==sorted(ids)
    assert second["next_after"] is None
    # Test fixture must not leave the global shared pool quarantined.
    for owner,instance in ((uid,iid),(foreign,other)):
        scope=LocalConfigurationAuthority(owner,instance,uuid4())
        for row in call(dsn,list_unknown,scope)["records"]:
            command=ReconcileChange(request_id=uuid4(),operation_id=UUID(row["operation_id"]),
                expected_version=row["version"],outcome="FAILED",evidence_id=uuid4())
            draft=call(dsn,preview_reconciliation,scope,command)
            assert call(dsn,apply_reconciliation,scope,command,
                        confirmed_sha256=draft["approval_sha256"])["result_status"]=="FAILED"
