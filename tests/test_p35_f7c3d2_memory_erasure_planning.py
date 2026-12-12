"""Real scoped pending requests, owner lineage, bounded inventory and write fences."""
from dataclasses import replace
from io import StringIO
import json
from uuid import UUID,uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.admin_cli import main
from persona_agent.local_admin_core import RetentionAdmin
from persona_agent.memory_erasure_contracts import MemoryErasurePlanRequest
from persona_agent.memory_erasure_planning import preview_memory_erasure_plan
from persona_agent.memory import admit_memory,amend_memory,search_memories
from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
from persona_agent.runtime import PermissionDenied,VersionConflict
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_phase2_memory import turn,candidate,correction
from test_mvp05d5_metamemory import _ask
from test_mvp07a_application import provision,invoke
from test_p35_f5c1_operational_admin import change,preview,approve
from test_p35_f7c3_retention_review import pending
from test_p35_f1_inspection import snapshot


def count(plan,surface,basis=None):
    rows=[r for r in plan["groups"] if r["surface"]==surface and (basis is None or r["match_basis"]==basis)]
    assert len(rows)==1,rows
    return rows[0]["observed_count_lower_bound"]


def pending_with_history(dsn,uid,iid,app):
    cred=provision(dsn,uid,iid)
    conv=cred.conversation_id
    source=turn(dsn,uid,iid,conv,"I drive a Toyota Camry.")
    saved=call(dsn,admit_memory,actor(uid),candidate(iid,conv,source,kind="FACT",
        predicate="car",value="Toyota Camry",quote="I drive a Toyota Camry."))
    _,known=_ask(dsn,uid,iid,"What car do I drive?")
    assert "Toyota Camry" in known.text
    newer=turn(dsn,uid,iid,conv,"Actually, I now drive a Honda Civic.")
    amendment=correction(iid,conv,newer,saved.memory_id,value="Honda Civic",
                         quote="Actually, I now drive a Honda Civic.")
    corrected=call(dsn,amend_memory,actor(uid),amendment)
    assert corrected.version==2
    # Deliberately seed legacy summary/job lineage through the actual schema.
    # This is fixture-only: no new production import or write surface.
    summary,episode,job=uuid4(),uuid4(),uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction():
            conn.execute("""INSERT INTO conversation_summaries(summary_id,conversation_id,user_id,instance_id,
                         start_sequence,end_sequence,first_turn_id,last_turn_id,source_digest,summary_text,model_id)
                         VALUES(%s,%s,%s,%s,1,1,%s,%s,%s,'synthetic private summary','fixture')""",
                         (summary,conv,uid,iid,source.turn_id,source.turn_id,"0"*64))
            conn.execute("""INSERT INTO memory_episodes(episode_id,summary_id,conversation_id,user_id,instance_id,
                         source_turn_id,source_sequence,source_quote,source_turn_at,topic,description,confidence)
                         SELECT %s,%s,%s,%s,%s,turn_id,sequence,'I drive a Toyota Camry.',created_at,
                                'synthetic private topic','synthetic private episode',0.8
                         FROM conversation_turns WHERE turn_id=%s AND user_id=%s AND instance_id=%s""",
                         (episode,summary,conv,uid,iid,source.turn_id,uid,iid))
            conn.execute("""INSERT INTO cognitive_jobs(operation_id,conversation_id,user_id,instance_id,
                         expected_generation,start_sequence,end_sequence)
                         VALUES(%s,%s,%s,%s,1,1,1)""",(job,conv,uid,iid))
    assert approve(app,cred,preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,2)))["result_version"]==3
    p=preview(app,cred,change("REQUEST_MEMORY_ERASURE",saved.memory_id,3))
    assert approve(app,cred,p)["result_status"]=="ERASURE_PENDING"
    request=MemoryErasurePlanRequest(memory_id=saved.memory_id,erasure_request_id=UUID(p["request_id"]),requested_version=3)
    return cred,request,source,newer,amendment,corrected


def test_inventory_known_dependencies_scope_and_read_only(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred,request,source,newer,amendment,corrected=pending_with_history(dsn,uid,iid,app)
    _,foreign_source,foreign_saved,_=pending(dsn,foreign,fid,app)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    before=snapshot(dsn,uid)
    with psycopg.connect(dsn,autocommit=True) as conn:
        revisions=conn.execute("SELECT * FROM memory_revisions WHERE memory_id=%s ORDER BY version",(request.memory_id,)).fetchall()
    plan=call(dsn,preview_memory_erasure_plan,auth,request)
    assert plan["type"]=="memory_erasure_plan" and plan["read_only"]
    assert plan["target"]["requested_target_current"] and plan["target"]["record_status"]=="RETRACTED"
    assert plan["target"]["erasure_status"]=="PENDING_RETENTION_REVIEW"
    for flag in ("inventory_complete","erasure_authorized","erasure_confirmed","propagation_complete",
                 "execution_authorized","selection_changed","policy_enforced"):
        assert plan[flag] is False
    assert "approval_sha256" not in plan
    assert "DEPLOYMENT_POLICY_NOT_VERIFIED" in plan["blockers"]
    assert str(source.turn_id) in plan["source_turn_ids"] and str(newer.turn_id) in plan["source_turn_ids"]
    assert count(plan,"memory_records","EXACT_MEMORY_ID")==1
    assert count(plan,"memory_revisions","EXACT_MEMORY_ID")==3
    assert count(plan,"memory_recall_observations","EXACT_MEMORY_REF")>=1
    assert count(plan,"conversation_responses")>=1
    assert count(plan,"conversation_summaries","LEGACY_RANGE_ONLY")>=1
    assert count(plan,"memory_episodes")>=1 and count(plan,"cognitive_jobs")>=1
    assert count(plan,"events")>=4 and count(plan,"outbox")>=4
    assert count(plan,"operational_admin_approvals")==2
    assert not plan["truncated_groups"]
    raw=json.dumps(plan)
    for private in ("Toyota Camry","Honda Civic","synthetic private","favorite_drink",str(foreign),
                    str(fid),str(foreign_saved.memory_id),str(foreign_source.turn_id),str(sibling)):
        assert private not in raw
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_memory_erasure_plan,wrong,request)
    for wrong in (request.model_copy(update={"erasure_request_id":uuid4()}),
                  request.model_copy(update={"requested_version":2}),
                  request.model_copy(update={"memory_id":uuid4()})):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_memory_erasure_plan,auth,wrong)
    assert snapshot(dsn,uid)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT * FROM memory_revisions WHERE memory_id=%s ORDER BY version",
                            (request.memory_id,)).fetchall()==revisions
    assert invoke(app,cred,"memory-erasure-plan")["code"]=="INVALID_REQUEST"
    # Historical correction receipt remains a receipt, not a new mutation.
    assert call(dsn,amend_memory,actor(uid),amendment).replayed
    assert call(dsn,search_memories,actor(uid),iid,"car")==()


def test_pending_revision_cannot_reactivate_but_ordinary_retraction_remains_correctable(dsn):
    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred,source,saved,p=pending(dsn,uid,iid,app)
    conv=cred.conversation_id
    newer=turn(dsn,uid,iid,conv,"Actually my favorite drink is coffee.")
    attempt=correction(iid,conv,newer,saved.memory_id,version=2)
    before=snapshot(dsn,uid)
    with pytest.raises(VersionConflict,match="pending erasure"):
        call(dsn,amend_memory,actor(uid),attempt)
    assert snapshot(dsn,uid)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error,match="pending memory erasure"):
            conn.execute("UPDATE memory_records SET record_status='ACTIVE',version=version+1 WHERE memory_id=%s",
                         (saved.memory_id,))
        assert conn.execute("SELECT record_status,version FROM memory_records WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()==("RETRACTED",2)
    assert call(dsn,search_memories,actor(uid),iid,"favorite drink")==()
    # Existing ordinary retraction semantics have not been globally changed.
    other,other_iid=seed(dsn)
    oc=uuid4()
    origin=turn(dsn,other,other_iid,oc,"My favorite drink is tea.")
    old=call(dsn,admit_memory,actor(other),candidate(other_iid,oc,origin))
    withdrawal=turn(dsn,other,other_iid,oc,"Please retract my favorite drink report.")
    call(dsn,amend_memory,actor(other),correction(other_iid,oc,withdrawal,old.memory_id,
        action="RETRACT",quote="Please retract my favorite drink report."))
    replacement=turn(dsn,other,other_iid,oc,"Actually my favorite drink is coffee.")
    assert call(dsn,amend_memory,actor(other),correction(other_iid,oc,replacement,old.memory_id,version=2)).version==3


def test_truncated_preview_and_native_cli_inactive_scope(dsn,monkeypatch):
    import persona_agent.memory_erasure_planning as planning
    uid,iid,sibling=seed(dsn,two=True)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,request,source,newer,_,_=pending_with_history(dsn,uid,iid,app)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(expected_instance_id=iid,
        target_instance_id=sibling,expected_generation=1,idempotency_key=str(uuid4())))
    before=snapshot(dsn,uid)
    monkeypatch.setattr(planning,"SOURCE_LIMIT",1)
    monkeypatch.setattr(planning,"ROW_LIMIT",1)
    truncated=call(dsn,preview_memory_erasure_plan,auth,request)
    assert len(truncated["source_turn_ids"])==1
    assert "source_turn_anchors:DIRECT_OR_SAME_SLOT" in truncated["truncated_groups"]
    assert "memory_revisions:EXACT_MEMORY_ID" in truncated["truncated_groups"]
    assert "INVENTORY_BOUNDS_REACHED" in truncated["blockers"]
    assert count(truncated,"memory_revisions","EXACT_MEMORY_ID")==2
    assert not truncated["inventory_complete"] and not truncated["erasure_authorized"]
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(auth.principal_id)}
    native=RetentionAdmin(env)
    result=native.plan(request.memory_id,request.erasure_request_id,request.requested_version)
    assert result["request"]==request.model_dump(mode="json") and native.pending is None
    out,err=StringIO(),StringIO()
    assert main(["memory-erasure-plan","--memory",str(request.memory_id),"--request",str(request.erasure_request_id),
                 "--version",str(request.requested_version)],env=env,stdout=out,stderr=err)==0,err.getvalue()
    assert json.loads(out.getvalue())["truncated_groups"]==truncated["truncated_groups"]
    assert snapshot(dsn,uid)==before
