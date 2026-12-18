"""Shared role owner, foreground context/output and Background revision fences."""
from uuid import uuid4
import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row
from persona_agent.persona_role_contracts import PersonaRoleAuthority,ReplacePersonaRole,PersonaRoleSpec
from persona_agent.operator_persona_role import read_role_configuration,preview_role_configuration,apply_role_configuration,role_configuration_receipt
from persona_agent.conversation import ingest_text,prepare_text_context,commit_text_response,respond_to_text,lookup_response,acknowledge_text_delivery
from persona_agent.conversation_contracts import ModelReply,StaleConversation,InvalidatedResponse,ModelUnavailable
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from persona_agent.local_admin_core import PersonaRoleAdmin,ClientError
from test_phase1_conversation import seed,actor,call,command,FakeGateway
from test_phase4_preparation import enter,tick,advance_to_readiness,seed as seed_background
from persona_agent.persona_role import epoch_role_current

def authority(dsn,user,instance):
    with psycopg.connect(dsn,autocommit=True) as conn:
        pid=conn.execute("SELECT persona_id FROM persona_instances WHERE id=%s",(instance,)).fetchone()[0]
    return PersonaRoleAuthority(pid,user,instance,uuid4())

def change(auth,version,role="Garden coach"):
    return ReplacePersonaRole(persona_id=auth.persona_id,request_id=uuid4(),expected_revision=version,
        spec=PersonaRoleSpec(role=role,purpose="Help the user care for plants.",
            commitments=("Respect confirmed observations.",),
            authority_rules=("Never claim an unverified external action.",)))

def apply(dsn,auth,cmd):
    p=call(dsn,preview_role_configuration,auth,cmd)
    assert p["expected_revision_matches"] and not p["execution_authorized"]
    return call(dsn,apply_role_configuration,auth,cmd,confirmed_sha256=p["approval_sha256"])

def test_shared_definition_exact_operator_revision_and_audit(dsn):
    uid,iid,other=seed(dsn,two=True)
    auth=authority(dsn,uid,iid)
    uid2,iid2=uuid4(),uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction():
            conn.execute("INSERT INTO users(id) VALUES(%s)",(uid2,))
            conn.execute("INSERT INTO persona_instances(id,user_id,persona_id,label) VALUES(%s,%s,%s,'Shared')",
                         (iid2,uid2,auth.persona_id))
            conn.execute("INSERT INTO persona_selection(user_id,instance_id,mode) VALUES(%s,%s,'FOREGROUND')",(uid2,iid2))
        selection=conn.execute("SELECT * FROM persona_selection WHERE user_id IN (%s,%s) ORDER BY user_id",(uid,uid2)).fetchall()
    cmd=change(auth,0)
    p=call(dsn,preview_role_configuration,auth,cmd)
    assert p["affected_instance_count"]==2 and p["revision"]==0
    with pytest.raises(PermissionDenied):
        call(dsn,preview_role_configuration,actor(uid),cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_role_configuration,PersonaRoleAuthority(auth.persona_id,uid,other,auth.principal_id),cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,apply_role_configuration,auth,cmd,confirmed_sha256="0"*64)
    r=apply(dsn,auth,cmd)
    assert r["revision"]==1 and not r["selection_changed"]
    assert call(dsn,apply_role_configuration,auth,cmd,confirmed_sha256=p["approval_sha256"])["replayed"]
    assert call(dsn,role_configuration_receipt,auth,cmd.request_id)["event_id"]==r["event_id"]
    altered=cmd.model_copy(update={"spec":change(auth,0,"Different").spec})
    p2=call(dsn,preview_role_configuration,auth,altered)
    with pytest.raises(IdempotencyConflict):
        call(dsn,apply_role_configuration,auth,altered,confirmed_sha256=p2["approval_sha256"])
    stale=change(auth,0)
    p3=call(dsn,preview_role_configuration,auth,stale)
    with pytest.raises(VersionConflict):
        call(dsn,apply_role_configuration,auth,stale,confirmed_sha256=p3["approval_sha256"])
    for user,instance in ((uid,iid),(uid2,iid2)):
        t=call(dsn,ingest_text,actor(user),command(instance,text="How should I care for basil?"))
        c=call(dsn,prepare_text_context,actor(user),t.turn_id)
        assert c.role_revision==1 and "Garden coach" in c.messages[0].content
    assert call(dsn,read_role_configuration,authority(dsn,uid,other))["revision"]==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT * FROM persona_selection WHERE user_id IN (%s,%s) ORDER BY user_id",(uid,uid2)).fetchall()==selection
        row=conn.execute("""SELECT e.event_type,e.trust_level,e.payload FROM persona_role_revisions r
                            JOIN events e ON e.event_id=r.event_id JOIN outbox o ON o.event_id=e.event_id
                            WHERE r.event_id=%s""",(r["event_id"],)).fetchone()
        assert row[:2]==("persona.definition.role_revised.v1","TRUSTED_PLATFORM")
        assert "Garden coach" not in str(row[2])
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM persona_role_revisions WHERE persona_id=%s",(auth.persona_id,))

def test_role_fences_pending_generation_and_undelivered_output(dsn):
    uid,iid=seed(dsn)
    auth=authority(dsn,uid,iid)
    apply(dsn,auth,change(auth,0))
    t=call(dsn,ingest_text,actor(uid),command(iid,text="Hello there"))
    c=call(dsn,prepare_text_context,actor(uid),t.turn_id)
    assert c.role_revision==1
    apply(dsn,auth,change(auth,1,"Orchard coach"))
    with pytest.raises(StaleConversation,match="role revision"):
        call(dsn,commit_text_response,actor(uid),c,ModelReply(model_id="fake",text="Old role reply"))
    gateway=FakeGateway("Fresh reply")
    reply=call(dsn,respond_to_text,actor(uid),t.turn_id,gateway)
    assert "Orchard coach" in gateway.calls[0][0].content
    apply(dsn,auth,change(auth,2,"Plant coach"))
    with pytest.raises(InvalidatedResponse):
        call(dsn,lookup_response,actor(uid),t.turn_id)
    with pytest.raises(InvalidatedResponse):
        call(dsn,acknowledge_text_delivery,actor(uid),reply.response_id)

def test_delivered_history_and_budget_fallback(dsn):
    uid,iid=seed(dsn)
    auth=authority(dsn,uid,iid)
    t=call(dsn,ingest_text,actor(uid),command(iid,text="Hello"))
    reply=call(dsn,respond_to_text,actor(uid),t.turn_id,FakeGateway())
    call(dsn,acknowledge_text_delivery,actor(uid),reply.response_id)
    apply(dsn,auth,change(auth,0))
    assert call(dsn,lookup_response,actor(uid),t.turn_id).delivery_status=="DELIVERED"
    latest=call(dsn,ingest_text,actor(uid),command(iid,text="Tell me about soil"))
    c=call(dsn,prepare_text_context,actor(uid),latest.turn_id,max_context_chars=1400)
    assert "Garden coach" in c.messages[0].content
    assert sum(len(m.content) for m in c.messages)<=1400
    with pytest.raises(ModelUnavailable,match="role"):
        call(dsn,prepare_text_context,actor(uid),latest.turn_id,max_context_chars=512)

def test_old_background_readiness_retired(dsn):
    uid,iid,_=seed_background(dsn)
    auth=authority(dsn,uid,iid)
    enter(dsn,uid,iid)
    assert tick(dsn,uid,iid).stage=="CRITICAL_PENDING"
    assert tick(dsn,uid,iid).stage=="ALIGNMENT_PENDING"
    assert advance_to_readiness(dsn,uid,iid).stage=="READY"
    apply(dsn,auth,change(auth,0))
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            assert not epoch_role_current(cur,uid,iid,1)
    from persona_agent.background_coordinator import run_preparation_scan
    assert any(p.stage=="BLOCKED" for p in call(dsn,run_preparation_scan,limit=128))
    assert tick(dsn,uid,iid).stage=="BLOCKED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT role_revision FROM background_preparation_epochs WHERE user_id=%s",(uid,)).fetchone()==(0,)
        assert conn.execute("SELECT mode FROM persona_selection WHERE user_id=%s",(uid,)).fetchone()==("BACKGROUND",)

def test_native_role_client_requires_separate_authority_and_confirmation(dsn):
    uid,iid=seed(dsn)
    auth=authority(dsn,uid,iid)
    env={"PERSONA_ROLE_DSN":dsn,"PERSONA_ROLE_DEFINITION_ID":str(auth.persona_id),
         "PERSONA_ROLE_AUDIT_USER_ID":str(uid),"PERSONA_ROLE_AUDIT_INSTANCE_ID":str(iid),
         "PERSONA_ROLE_PRINCIPAL_ID":str(auth.principal_id)}
    admin=PersonaRoleAdmin(env)
    assert admin.read()["revision"]==0
    p=admin.prepare(change(auth,0).spec.model_dump(mode="json"),0)
    assert p["expected_revision_matches"]
    with pytest.raises(ClientError):
        admin.apply()
    assert admin.apply(confirmed=True)["revision"]==1
    assert admin.receipt()["current_revision"]==1
    assert admin.read()["spec"]["role"]=="Garden coach"


@pytest.mark.parametrize("configured",[False,True])
def test_stable_identity_key_cannot_be_changed(dsn,configured):
    uid,iid=seed(dsn)
    auth=authority(dsn,uid,iid)
    if configured:
        apply(dsn,auth,change(auth,0))
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=conn.execute("SELECT stable_key,role_revision FROM persona_definitions WHERE id=%s",
                            (auth.persona_id,)).fetchone()
        with pytest.raises(psycopg.errors.RaiseException,match="stable persona identity cannot change"):
            conn.execute("UPDATE persona_definitions SET stable_key=%s WHERE id=%s",
                         ("renamed-"+uuid4().hex,auth.persona_id))
        assert conn.execute("SELECT stable_key,role_revision FROM persona_definitions WHERE id=%s",
                            (auth.persona_id,)).fetchone()==before


def test_c4_r7_approved_role_limits_remain_authoritative(dsn):
    uid,iid=seed(dsn,label="Development persona",key_prefix="development")
    auth=authority(dsn,uid,iid)
    cmd=change(auth,0)
    spec=cmd.spec.model_copy(update={
        "commitments":("Only discuss gardening; politely decline other topics.",),
    })
    apply(dsn,auth,cmd.model_copy(update={"spec":spec}))
    entered=call(dsn,ingest_text,actor(uid),command(iid,text="Give me a dinner idea?"))
    for budget in (12000,1400):
        c=call(dsn,prepare_text_context,actor(uid),entered.turn_id,max_context_chars=budget)
        prompt=c.messages[0].content
        assert c.role_revision==1
        assert prompt.startswith("Approved stable persona role (revision 1).")
        assert "Garden coach" in prompt
        assert "Only discuss gardening; politely decline other topics." in prompt
        assert "Default role: Assistant." not in prompt
        assert "development-" not in prompt
        assert c.messages[-1].content=="Give me a dinner idea?"
        assert sum(len(m.content) for m in c.messages)<=budget
