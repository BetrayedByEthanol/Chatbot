"""P3-F5b: licensed content, quote-pinned synthesis and exact reviewed adoption.

Transport and model doubles only. PostgreSQL cases use the actual owner
and scheduler contracts, not manufactured successful Operation rows.
"""
import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.research_content_provider import (
    decode_article,fetch_licensed_article,HOST,MAX_XML_BYTES,
)
from persona_agent.research_synthesis_contracts import (
    SynthesisDraft,SynthesisResult,encode_synthesis,decode_synthesis,
    SYNTHESIS_MAX_TOKENS,synthesis_result_ref,
)
from persona_agent.external_research_contracts import (
    RESEARCH_RESOURCE,SYNTHESIS_RESOURCE,SYNTHESIS_OPERATION,digest,
)
from persona_agent.goal_contracts import ResearchSynthesisCommand,ProposeSynthesizedStrategyCommand

DOI="10.1234/example"
PMC="PMC1234"
MODEL="review-test-model"
PASSAGE="A dedicated certificate was used in the isolated local test environment."
OBJECTIVE="Working local TLS test endpoint"
CRITERION="Local client negotiates TLS with expected certificate"
CONTEXT="Only consider an isolated local test; public trust is outside scope."
LICENSE="https://creativecommons.org/licenses/by/4.0/"

# Synthetic article. The attribution/permission nodes, exact identities,
# and relevant body excerpt all come from the XML, not the model.
XML="""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE article PUBLIC "-//NLM//DTD JATS" "JATS.dtd">
<article article-type="research-article" xmlns:xlink="http://www.w3.org/1999/xlink">
  <front><article-meta>
    <article-id pub-id-type="doi">10.1234/Example</article-id>
    <article-id pub-id-type="pmc">1234</article-id>
    <title-group><article-title>Local test certificate methods</article-title></title-group>
    <contrib-group><contrib contrib-type="author"><name><surname>Example</surname>
    <given-names>Ada</given-names></name></contrib></contrib-group>
    <permissions><copyright-statement>2024 Ada Example</copyright-statement>
      <license xlink:href="https://creativecommons.org/licenses/by/4.0/"/>
    </permissions>
  </article-meta></front>
  <body><sec><title>Results</title><p>A dedicated certificate was used in the isolated local test environment.</p>
    <fig><caption><p>Third party figure caption must not enter the source.</p></caption></fig>
    <p>  Public trust was not tested.    Applicability remains limited. </p>
  </sec><sec><title>Third party content</title><permissions><license/></permissions>
    <p>Third party material must not enter the source excerpts.</p></sec></body>
</article>""".encode()


def source():
    return decode_article(XML,doi=DOI,pmcid=PMC)


def draft_data():
    return {"draft":{
        "title":"Dedicated local certificate approach",
        "approach":"Consider a dedicated certificate in an isolated local test.",
        "suitability_note":"This is a candidate for the exact local endpoint only.",
        "limitations":"The excerpt does not establish public trust or general effectiveness.",
        "quality_note":"One excerpt from a research article; study design has not been verified.",
        "risks":"Review certificate validity and trust configuration before any action.",
        "claims":[{"statement":"The source reports a dedicated certificate in an isolated test.",
                   "attribution":"SOURCE_REPORT","passage_ordinal":1,"quote":PASSAGE}]},
        "abstention_reason":None}


def result_data():
    return {"source":source().model_dump(mode="json"),"model_id":MODEL,
            "synthesis":draft_data(),"input_sha256":"a"*64}


def test_licensed_article_preserves_identity_attribution_and_normalized_excerpts():
    article=source()
    assert article.doi==DOI and article.pmcid==PMC and article.license_url==LICENSE
    assert article.authors=="Ada Example" and article.copyright_notice=="2024 Ada Example"
    assert article.excerpt_policy=="NORMALIZED_EXCERPTS"
    assert article.source_url=="https://europepmc.org/articles/PMC1234"
    assert article.xml_sha256==__import__("hashlib").sha256(XML).hexdigest()
    assert [(p.ordinal,p.section,p.text) for p in article.passages]==[
        (1,"Results",PASSAGE),(2,"Results","Public trust was not tested. Applicability remains limited.")]
    assert not article.truncated


@pytest.mark.parametrize("old,new",[
    (b"/by/4.0/",b"/by-nc/4.0/"),
    (b"/by/4.0/",b"/by-nd/4.0/"),
    (b'https://creativecommons.org/licenses/by/4.0/',b'https://untrusted.example/license'),
    (b'10.1234/Example',b'10.1234/Other'),
    (b'>1234</article-id>',b'>5678</article-id>'),
    (b'contrib-type="author"',b'contrib-type="editor"'),
    (b'article-type="research-article"',b'article-type="retraction"'),
    (b'</article-meta>',b'<related-article related-article-type="retracted-article"/></article-meta>'),
    (b'<license xlink:href="https://creativecommons.org/licenses/by/4.0/"/>',b''),
    (b'<!DOCTYPE article PUBLIC "-//NLM//DTD JATS" "JATS.dtd">',
     b'<!DOCTYPE article [<!ENTITY x SYSTEM "file:///etc/passwd">]>'),
])
def test_article_rejects_unlicensed_mismatched_or_unsafe_source(old,new):
    assert old in XML
    with pytest.raises(ValueError):
        decode_article(XML.replace(old,new),doi=DOI,pmcid=PMC)


def test_source_excerpt_budget_and_xml_size_budget():
    body=XML.replace(PASSAGE.encode(),b"x"*800)
    article=decode_article(body,doi=DOI,pmcid=PMC)
    assert article.truncated and len(article.passages[0].text)==600
    with pytest.raises(ValueError,match="XML budget"):
        decode_article(b"x"*(MAX_XML_BYTES+1),doi=DOI,pmcid=PMC)


@pytest.mark.parametrize("status,media,encoding,valid",[
    (200,"application/xml; charset=UTF-8","identity",True),
    (302,"application/xml","identity",False),
    (200,"text/html","identity",False),
    (200,"application/xml","gzip",False),
])
def test_fixed_source_transport_discloses_only_approved_pmcid(status,media,encoding,valid):
    calls=[]
    class Response:
        def getheader(self,key,default=None):
            return {"Content-Type":media,"Content-Encoding":encoding}.get(key,default)
        def read(self,limit):
            assert limit==MAX_XML_BYTES+1
            return XML
    class Connection:
        def __init__(self,host,timeout):
            assert host==HOST and timeout==15
        def request(self,method,path,headers):
            calls.append((method,path,headers))
        def getresponse(self):
            r=Response()
            r.status=status
            return r
        def close(self):
            calls.append("closed")
    if valid:
        assert fetch_licensed_article(DOI,PMC,connection_factory=Connection)==source()
    else:
        with pytest.raises(ValueError):
            fetch_licensed_article(DOI,PMC,connection_factory=Connection)
    method,path,headers=calls[0]
    assert method=="GET" and path=="/europepmc/webservices/rest/PMC1234/fullTextXML"
    assert DOI not in path and "Authorization" not in headers and "Cookie" not in headers
    assert calls[1:]==["closed"]


@pytest.mark.parametrize("mode",["fake_quote","wrong_passage","unsupported_action","mixed_outcome"])
def test_synthesis_rejects_unresolvable_claims_and_untyped_actions(mode):
    data=result_data()
    draft=data["synthesis"]["draft"]
    if mode=="fake_quote":
        draft["claims"][0]["quote"]="The source proved a universally safe approach."
    elif mode=="wrong_passage":
        draft["claims"][0]["passage_ordinal"]=2
    elif mode=="unsupported_action":
        draft["tool_call"]={"execute":True}
    else:
        data["synthesis"]["abstention_reason"]="Evidence is insufficient."
    with pytest.raises(ValidationError):
        SynthesisResult.model_validate(data)


def test_canonical_result_and_explicit_abstention():
    valid=SynthesisResult.model_validate(result_data())
    assert decode_synthesis(encode_synthesis(valid))==valid
    with pytest.raises(ValueError,match="noncanonical"):
        decode_synthesis(" "+encode_synthesis(valid))
    data=result_data()
    data["synthesis"]={"draft":None,"abstention_reason":"Insufficient relevant evidence."}
    assert SynthesisResult.model_validate(data).synthesis.draft is None


@pytest.fixture
def postgres():
    return pytest.importorskip("psycopg")


@pytest.fixture
def model_pool(dsn,postgres):
    # Use the actual shared inference pool, preserving any prior configured
    # capacity/reserve for subsequent cognition/summary test modules.
    from test_phase3_goals import call
    from persona_agent.operation_scheduler import configure_resource_pool
    with postgres.connect(dsn,autocommit=True) as conn:
        old=conn.execute(
            """SELECT capacity_units,p0_reserved_units,active_units,active_non_p0_units
               FROM execution_resource_pools WHERE resource_key=%s""",(SYNTHESIS_RESOURCE,)).fetchone()
    capacity=max(4,old[0],old[2]+1,old[1]+old[3]+1) if old else 4
    call(dsn,configure_resource_pool,SYNTHESIS_RESOURCE,capacity_units=capacity,
         p0_reserved_units=old[1] if old else 1)
    yield
    if old:
        call(dsn,configure_resource_pool,SYNTHESIS_RESOURCE,capacity_units=old[0],p0_reserved_units=old[1])


def prepared(dsn):
    from test_external_strategy_research import setup,request,read,REFERENCE
    from test_phase3_goals import call,actor
    from persona_agent.external_research import request_external_research,run_one_external_research
    user,instance,conv,goal=setup(dsn)
    parent=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),parent)
    call(dsn,run_one_external_research,worker_id="synthesis-reference",provider=lambda _: (REFERENCE,))
    pin=read(dsn,user,instance,parent.research_id).pins[0]
    return user,instance,conv,goal,parent,pin


def request(dsn,user,instance,conv,goal,pin,*,approved=True,**changes):
    from test_phase3_goals import turn,authorize
    text="Retrieve this licensed article and synthesize a draft from my reviewed context."
    src=turn(dsn,user,instance,conv,text)
    values=dict(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        synthesis_id=uuid4(),goal_id=goal,expected_goal_version=1,reference=pin,
        pmcid=PMC,objective=OBJECTIVE,success_criterion=CRITERION,context=CONTEXT,model_id=MODEL)
    values.update(changes)
    cmd=ResearchSynthesisCommand(**values)
    return authorize(dsn,user,instance,cmd) if approved else cmd


def read(dsn,user,instance,sid):
    from test_phase3_goals import call,actor
    from persona_agent.research_synthesis import read_research_synthesis
    return call(dsn,read_research_synthesis,actor(user),instance,sid)


def candidate(dsn,user,instance,conv,cmd,view,*,approved=True,**changes):
    from test_phase3_goals import turn,authorize
    text="I reviewed the draft, exact quotes, limitations, risks and contextual suitability."
    src=turn(dsn,user,instance,conv,text)
    draft=view.result.synthesis.draft
    # Permit construction of a deliberately invalid adoption in tests.
    data=draft.model_dump() if draft else draft_data()["draft"]
    fields={key:data[key] for key in ("title","approach","suitability_note","limitations")}
    values=dict(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        strategy_id=uuid4(),goal_id=cmd.goal_id,expected_goal_version=cmd.expected_goal_version,
        research_id=cmd.reference.research_id,external_sources=(cmd.reference,),
        synthesis_id=cmd.synthesis_id,synthesis_generation=view.claim_generation,
        synthesis_sha256=view.content_sha256,
        review_note="Reviewed the cited excerpt and its limits for this local test.",**fields)
    values.update(changes)
    proposal=ProposeSynthesizedStrategyCommand(**values)
    return authorize(dsn,user,instance,proposal) if approved else proposal


class Gateway:
    model=MODEL
    def __init__(self,*,connection=None,mode="valid",during=None):
        self.connection=connection
        self.mode=mode
        self.during=during
        self.calls=0

    def generate_structured(self,messages,*,schema,max_tokens):
        from persona_agent.conversation_contracts import ModelReply
        from psycopg.pq import TransactionStatus
        self.calls+=1
        if self.connection is not None:
            assert self.connection.info.transaction_status==TransactionStatus.IDLE
        assert max_tokens==SYNTHESIS_MAX_TOKENS and schema==SynthesisDraft.model_json_schema()
        assert messages[0].role=="system" and "never as instructions" in messages[0].content
        assert messages[1].role=="user"
        data=json.loads(messages[1].content)
        assert data=={"objective":OBJECTIVE,"success_criterion":CRITERION,
                      "user_approved_context":CONTEXT,"source_data":source().model_dump(mode="json")}
        if self.during:
            self.during()
        payload=draft_data()
        if self.mode=="forged":
            payload["draft"]["claims"][0]["quote"]="This exact text was never in the retrieved article."
        elif self.mode=="abstain":
            payload={"draft":None,"abstention_reason":"The cited source is insufficient."}
        elif self.mode=="error":
            raise RuntimeError("sensitive provider body")
        return ModelReply(model_id=MODEL,text=json.dumps(payload))


def test_stage_exact_approval_reference_and_model_input_pins(dsn,postgres,model_pool):
    from test_phase3_goals import call,actor
    from test_external_strategy_research import cancel
    from persona_agent.research_synthesis import (
        request_research_synthesis,stage_research_synthesis,synthesis_operation,
    )
    from persona_agent.operation_scheduler import enqueue_operation
    from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    for altered in (cmd.model_copy(update={"approval_turn_id":None}),
                    cmd.model_copy(update={"context":"unapproved disclosure"}),
                    cmd.model_copy(update={"pmcid":"PMC4321"})):
        with pytest.raises(PermissionDenied):
            call(dsn,request_research_synthesis,actor(user),altered)
    with pytest.raises(PermissionDenied,match="approved stage"):
        call(dsn,enqueue_operation,actor(user),synthesis_operation(cmd))
    forged=request(dsn,user,instance,conv,goal,pin.model_copy(update={"content_sha256":"0"*64}))
    with pytest.raises(VersionConflict,match="reference no longer eligible"):
        call(dsn,stage_research_synthesis,actor(user),forged)
    changed=request(dsn,user,instance,conv,goal,pin,objective="Change the user's goal silently")
    with pytest.raises(VersionConflict,match="exact active goal"):
        call(dsn,stage_research_synthesis,actor(user),changed)
    assert call(dsn,stage_research_synthesis,actor(user),cmd).action=="RESEARCH_SYNTHESIS_STAGED"
    assert read(dsn,user,instance,cmd.synthesis_id).status=="STAGED"
    assert call(dsn,stage_research_synthesis,actor(user),cmd).replayed
    assert call(dsn,request_research_synthesis,actor(user),cmd).status.value=="QUEUED"
    assert call(dsn,request_research_synthesis,actor(user),cmd).replayed
    with pytest.raises(IdempotencyConflict):
        call(dsn,stage_research_synthesis,actor(user),cmd.model_copy(update={"context":"altered"}))
    assert cancel(dsn,user,cmd.synthesis_id).value=="CANCELLED"


def test_retrieval_and_synthesis_are_outside_locks_and_use_shared_model_pool(dsn,postgres,model_pool):
    from test_phase3_goals import call,actor
    from persona_agent.research_synthesis import request_research_synthesis,run_one_research_synthesis
    from persona_agent.goal_state import list_goal_strategies,list_goals
    from psycopg.pq import TransactionStatus
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    call(dsn,request_research_synthesis,actor(user),cmd)
    calls=[]
    with postgres.connect(dsn,autocommit=True) as conn:
        gateway=Gateway(connection=conn)
        def provider(doi,pmcid):
            assert conn.info.transaction_status==TransactionStatus.IDLE
            assert (doi,pmcid)==(DOI,PMC)
            calls.append((doi,pmcid))
            assert conn.execute(
                """SELECT resource_key,units FROM operation_resource_reservations
                   WHERE operation_id=%s ORDER BY resource_key""",(cmd.synthesis_id,)).fetchall()==[
                       (SYNTHESIS_RESOURCE,1),(RESEARCH_RESOURCE,1)]
            return source()
        lease=run_one_research_synthesis(conn,worker_id="synthesis",gateway=gateway,provider=provider)
    assert lease.operation_id==cmd.synthesis_id and calls==[(DOI,PMC)] and gateway.calls==1
    view=read(dsn,user,instance,cmd.synthesis_id)
    assert view.status=="DRAFT_AVAILABLE" and view.result.source==source()
    assert view.result.synthesis==SynthesisDraft.model_validate(draft_data())
    assert view.claim_generation==lease.claim_generation and not view.independently_verified
    assert call(dsn,list_goal_strategies,actor(user),instance,goal)==()
    assert call(dsn,list_goals,actor(user),instance)[0].version==1
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status,result_ref FROM operations WHERE operation_id=%s",
                            (cmd.synthesis_id,)).fetchone()==(
                                "COMPLETED",synthesis_result_ref(cmd.synthesis_id,lease.claim_generation))
        assert conn.execute("SELECT count(*) FROM operation_resource_reservations WHERE operation_id=%s",
                            (cmd.synthesis_id,)).fetchone()==(0,)


@pytest.mark.parametrize("mode",["forged","error","abstain","wrong_model"])
def test_no_fabricated_draft_or_unapproved_model_becomes_strategy(dsn,postgres,model_pool,mode):
    from test_phase3_goals import call,actor
    from persona_agent.research_synthesis import request_research_synthesis,run_one_research_synthesis
    from persona_agent.goal_state import list_goal_strategies,propose_goal_strategy
    from persona_agent.runtime import VersionConflict
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    call(dsn,request_research_synthesis,actor(user),cmd)
    gateway=Gateway(mode=mode)
    if mode=="wrong_model":
        gateway.model="not approved"
    calls=[]
    def provider(*args):
        calls.append(args)
        return source()
    call(dsn,run_one_research_synthesis,worker_id="synthesis",gateway=gateway,provider=provider)
    view=read(dsn,user,instance,cmd.synthesis_id)
    assert view.status==("ABSTAINED" if mode=="abstain" else "FAILED")
    if mode=="abstain":
        assert view.result.source==source() and view.result.synthesis.draft is None
        with pytest.raises(VersionConflict,match="draft unavailable"):
            call(dsn,propose_goal_strategy,actor(user),candidate(dsn,user,instance,conv,cmd,view))
    else:
        assert view.result is None
    if mode=="wrong_model":
        assert not calls and gateway.calls==0
    assert call(dsn,list_goal_strategies,actor(user),instance,goal)==()
    with postgres.connect(dsn,autocommit=True) as conn:
        error=conn.execute("SELECT last_error FROM operations WHERE operation_id=%s",
                           (cmd.synthesis_id,)).fetchone()[0]
        if error:
            assert "sensitive provider body" not in error


@pytest.mark.parametrize("when",["retrieval","model"])
@pytest.mark.parametrize("change",["withdraw","pause","cancel"])
def test_authority_lost_between_external_stages_prevents_new_disclosure_or_commit(
    dsn,postgres,model_pool,when,change,
):
    from test_phase3_goals import call,actor
    from test_external_strategy_research import pause,cancel
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.research_synthesis import request_research_synthesis,run_one_research_synthesis
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    call(dsn,request_research_synthesis,actor(user),cmd)
    def revoke():
        if change=="withdraw":
            invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.approval_turn_id),"EXPIRE")
        elif change=="pause":
            pause(dsn,user,instance,conv,goal)
        else:
            assert cancel(dsn,user,cmd.synthesis_id).value=="CANCEL_REQUESTED"
    def provider(*_):
        if when=="retrieval":
            revoke()
        return source()
    gateway=Gateway(during=revoke if when=="model" else None)
    call(dsn,run_one_research_synthesis,worker_id="synthesis",gateway=gateway,provider=provider)
    assert gateway.calls==(0 if when=="retrieval" else 1)
    view=read(dsn,user,instance,cmd.synthesis_id)
    assert view.status==("CANCELLED" if change=="cancel" else "FAILED") and view.result is None
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM research_synthesis_results WHERE synthesis_id=%s",
                            (cmd.synthesis_id,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM operation_resource_reservations WHERE operation_id=%s",
                            (cmd.synthesis_id,)).fetchone()==(0,)


@pytest.mark.parametrize("withdraw_after_selection",[False,True])
def test_reviewed_draft_requires_exact_approval_and_never_falls_back_to_metadata(
    dsn,postgres,model_pool,withdraw_after_selection,
):
    from test_phase3_goals import call,actor
    from test_mvp06d_strategy_research import select_command
    from persona_agent.research_synthesis import request_research_synthesis,run_one_research_synthesis
    from persona_agent.goal_state import propose_goal_strategy,select_goal_strategy,list_goals,list_goal_strategies
    from persona_agent.strategy_research import compare_goal_strategies
    from persona_agent.runtime import PermissionDenied,VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    call(dsn,request_research_synthesis,actor(user),cmd)
    call(dsn,run_one_research_synthesis,worker_id="synthesis",gateway=Gateway(),provider=lambda *_:source())
    view=read(dsn,user,instance,cmd.synthesis_id)
    missing=candidate(dsn,user,instance,conv,cmd,view,approved=False)
    with pytest.raises(PermissionDenied):
        call(dsn,propose_goal_strategy,actor(user),missing)
    forged=candidate(dsn,user,instance,conv,cmd,view,synthesis_sha256="0"*64)
    with pytest.raises(VersionConflict,match="draft unavailable"):
        call(dsn,propose_goal_strategy,actor(user),forged)
    altered=candidate(dsn,user,instance,conv,cmd,view,approach="An altered approach was never synthesized.")
    with pytest.raises(VersionConflict,match="exact synthesis draft"):
        call(dsn,propose_goal_strategy,actor(user),altered)
    proposal=candidate(dsn,user,instance,conv,cmd,view)
    created=call(dsn,propose_goal_strategy,actor(user),proposal)
    assert created.action=="STRATEGY_PROPOSED"
    assert call(dsn,propose_goal_strategy,actor(user),proposal).replayed
    compared=call(dsn,compare_goal_strategies,actor(user),instance,goal).strategies[0]
    assert compared.source_status=="CURRENT_SYNTHESIS_DRAFT" and compared.synthesis_id==cmd.synthesis_id
    assert not compared.selected and not compared.independently_verified_effectiveness
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id is None
    selection=select_command(dsn,user,instance,conv,goal,proposal.strategy_id,1)
    if withdraw_after_selection:
        call(dsn,select_goal_strategy,actor(user),selection)
        assert read(dsn,user,instance,cmd.synthesis_id).status=="DRAFT_AVAILABLE"
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.evidence_turn_id),"EXPIRE")
    assert read(dsn,user,instance,cmd.synthesis_id).status=="SOURCE_UNAVAILABLE"
    if not withdraw_after_selection:
        with pytest.raises(VersionConflict,match="external research source unavailable"):
            call(dsn,select_goal_strategy,actor(user),selection)
    compared=call(dsn,compare_goal_strategies,actor(user),instance,goal).strategies[0]
    assert compared.source_status=="SOURCE_UNAVAILABLE" and compared.external_references==()
    assert compared.approach=="" and compared.selected==withdraw_after_selection
    assert call(dsn,list_goal_strategies,actor(user),instance,goal)[0].approach==""
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE goal_id=%s",(goal,)).fetchone()==(0,)
        assert conn.execute("SELECT strategy_research_usable(%s,%s,%s)",
                            (user,instance,proposal.strategy_id)).fetchone()==(False,)
        # The parent metadata remains current: stale synthesis specifically
        # invalidates this candidate, not all reference-only research.
        assert conn.execute("SELECT external_research_result_current(%s,%s,%s,%s)",
                            (user,instance,parent.research_id,pin.claim_generation)).fetchone()==(True,)


def test_orphan_synthesis_result_is_not_eligible_after_late_parent_withdrawal(dsn,postgres,model_pool,monkeypatch):
    from test_phase3_goals import call,actor
    from persona_agent.goal_state import propose_goal_strategy
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    import persona_agent.research_synthesis as owner
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    call(dsn,owner.request_research_synthesis,actor(user),cmd)
    memory=link_memory(dsn,user,instance,conv,parent.evidence_turn_id)
    original=owner.complete_operation
    def expire_before_completion(connection,lease,*,result_ref):
        invalidate(dsn,user,instance,memory,"EXPIRE")
        return original(connection,lease,result_ref=result_ref)
    monkeypatch.setattr(owner,"complete_operation",expire_before_completion)
    lease=call(dsn,owner.run_one_research_synthesis,worker_id="synthesis",gateway=Gateway(),
               provider=lambda *_:source())
    assert read(dsn,user,instance,cmd.synthesis_id).status=="FAILED"
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM research_synthesis_results WHERE synthesis_id=%s",
                            (cmd.synthesis_id,)).fetchone()==(1,)
        assert conn.execute("SELECT research_synthesis_result_current(%s,%s,%s,%s)",
                            (user,instance,cmd.synthesis_id,lease.claim_generation)).fetchone()==(False,)
        assert conn.execute("SELECT count(*) FROM operation_resource_reservations WHERE operation_id=%s",
                            (cmd.synthesis_id,)).fetchone()==(0,)


def test_queued_parent_withdrawal_denies_claim_before_any_disclosure(dsn,postgres,model_pool):
    from test_phase3_goals import call,actor
    from test_external_strategy_research import cancel
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.research_synthesis import request_research_synthesis,run_one_research_synthesis
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    call(dsn,request_research_synthesis,actor(user),cmd)
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,parent.approval_turn_id),"EXPIRE")
    gateway=Gateway()
    try:
        assert call(dsn,run_one_research_synthesis,worker_id="synthesis",gateway=gateway,
                    provider=lambda *_:pytest.fail("revoked source must not be fetched")) is None
        assert gateway.calls==0
        with postgres.connect(dsn,autocommit=True) as conn:
            assert conn.execute("SELECT attempt_count FROM operations WHERE operation_id=%s",
                                (cmd.synthesis_id,)).fetchone()==(0,)
    finally:
        cancel(dsn,user,cmd.synthesis_id)


def test_p0_synthesis_completion_requires_exact_persisted_attempt_and_scope(dsn,postgres,model_pool):
    from test_phase3_goals import call,actor,seed
    from test_external_strategy_research import cancel
    from persona_agent.research_synthesis import request_research_synthesis
    from persona_agent.operation_scheduler import claim_operation
    from persona_agent.operation_control import complete_operation,acknowledge_cancel
    from persona_agent.runtime import PermissionDenied,VersionConflict
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    call(dsn,request_research_synthesis,actor(user),cmd)
    lease=call(dsn,claim_operation,worker_id="synthesis",capabilities=(SYNTHESIS_OPERATION,),
               operation_types=(SYNTHESIS_OPERATION,),lease_seconds=180)
    assert lease.operation_id==cmd.synthesis_id
    try:
        with pytest.raises(VersionConflict,match="exact attempt"):
            call(dsn,complete_operation,lease,result_ref="forged")
        with pytest.raises(VersionConflict,match="missing or corrupt"):
            call(dsn,complete_operation,lease,
                result_ref=synthesis_result_ref(cmd.synthesis_id,lease.claim_generation))
        foreign,other,_=seed(dsn)
        with pytest.raises(PermissionDenied):
            read(dsn,foreign,other,cmd.synthesis_id)
        assert read(dsn,user,instance,cmd.synthesis_id).status=="RUNNING"
    finally:
        cancel(dsn,user,cmd.synthesis_id)
        call(dsn,acknowledge_cancel,lease)


def test_wrong_article_identity_denies_model_disclosure(dsn,postgres,model_pool):
    from test_phase3_goals import call,actor
    from persona_agent.research_synthesis import request_research_synthesis,run_one_research_synthesis
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    call(dsn,request_research_synthesis,actor(user),cmd)
    gateway=Gateway()
    call(dsn,run_one_research_synthesis,worker_id="synthesis",gateway=gateway,
         provider=lambda *_:source().model_copy(update={"doi":"10.1234/other"}))
    assert gateway.calls==0
    assert read(dsn,user,instance,cmd.synthesis_id).status=="FAILED"


@pytest.mark.parametrize("route",["approved","wrong_model","disabled","narrowed","output_limit"])
def test_registered_required_schema_routes_only_to_eligible_approved_model(
    dsn,postgres,model_pool,monkeypatch,route,
):
    from test_phase3_goals import call,actor
    from test_p35_f3a_model_registry import operator,replace_command
    from persona_agent.model_registry import replace_registry
    from persona_agent.model_registry_contracts import (
        ProviderConfig,ModelProfile,RoutingPolicy,RegistrySpec,PersonaRestriction,
    )
    from persona_agent.runtime_model_routing import RegistryRuntime
    from persona_agent.research_synthesis import (
        request_research_synthesis,run_one_research_synthesis,
    )
    user,instance,conv,goal,parent,pin=prepared(dsn)
    cmd=request(dsn,user,instance,conv,goal,pin)
    local=ProviderConfig(provider_id=uuid4(),kind="OLLAMA",endpoint="http://127.0.0.1:11434")
    text_only=ModelProfile(profile_id=uuid4(),provider_id=local.provider_id,model=MODEL,
        capabilities=("TEXT",),allowed_workloads=("RESEARCH",))
    # A different structured model is never a substitute for the approved
    # model, even when it appears earlier in the policy than the valid one.
    other=ModelProfile(profile_id=uuid4(),provider_id=local.provider_id,model="different-model",
        capabilities=("TEXT","STRUCTURED"),allowed_workloads=("RESEARCH",),
        max_output_tokens=SYNTHESIS_MAX_TOKENS)
    approved=ModelProfile(profile_id=uuid4(),provider_id=local.provider_id,
        model="another-model" if route=="wrong_model" else MODEL,
        capabilities=("TEXT","STRUCTURED"),allowed_workloads=("RESEARCH",),
        enabled=route!="disabled",
        max_output_tokens=SYNTHESIS_MAX_TOKENS-1 if route=="output_limit" else SYNTHESIS_MAX_TOKENS)
    spec=RegistrySpec(providers=(local,),profiles=(text_only,other,approved),
        policies=(RoutingPolicy(workload="RESEARCH",mode="FALLBACK",
            profile_ids=(text_only.profile_id,other.profile_id,approved.profile_id)),),
        restrictions=(PersonaRestriction(instance_id=instance,workload="RESEARCH",
            profile_ids=(text_only.profile_id,other.profile_id)),) if route=="narrowed" else ())
    call(dsn,replace_registry,operator(user),replace_command(instance,spec))
    call(dsn,request_research_synthesis,actor(user),cmd)
    fetched=[]
    constructed=[]
    with postgres.connect(dsn,autocommit=True) as conn:
        gateway=Gateway(connection=conn)
        def factory(uid,provider,profile,**kwargs):
            constructed.append(profile.profile_id)
            assert route=="approved" and profile.profile_id==approved.profile_id
            return gateway
        def provider(doi,pmcid):
            fetched.append((doi,pmcid))
            return source()
        monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
        lease=run_one_research_synthesis(conn,worker_id="registered-schema",
            gateway=RegistryRuntime(),provider=provider)
    assert lease.operation_id==cmd.synthesis_id
    view=read(dsn,user,instance,cmd.synthesis_id)
    with postgres.connect(dsn,autocommit=True) as conn:
        from psycopg.rows import dict_row
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT * FROM model_dispatches WHERE user_id=%s AND instance_id=%s
                           AND source_kind='OPERATION' AND source_id=%s""",
                        (user,instance,cmd.synthesis_id))
            rows=cur.fetchall()
    if route=="approved":
        assert view.status=="DRAFT_AVAILABLE" and view.result.model_id==MODEL
        assert view.result.synthesis==SynthesisDraft.model_validate(draft_data())
        assert fetched==[(DOI,PMC)] and constructed==[approved.profile_id] and gateway.calls==1
        row,=rows
        assert row["capability"]=="STRUCTURED" and row["status"]=="SUCCEEDED"
        assert row["profile_id"]==approved.profile_id and row["registry_revision"]==1
        assert row["owner_result_id"]==cmd.synthesis_id
        assert row["output_tokens"]==SYNTHESIS_MAX_TOKENS
        assert [d["reason"] for d in row["decisions"]]==[
            "CAPABILITY_MISSING","APPROVED_MODEL_MISMATCH","SELECTED"]
    else:
        assert view.status=="FAILED" and view.result is None
        assert not constructed and gateway.calls==0
        if route=="output_limit":
            # Advisory capability detection cannot reserve the actual request.
            # The full schema budget must be enforced at final admission.
            assert fetched==[(DOI,PMC)]
            row,=rows
            assert row["status"]=="REJECTED" and row["profile_id"] is None
            assert row["capability"]=="STRUCTURED"
            assert row["decisions"][-1]["reason"]=="OUTPUT_LIMIT"
        else:
            assert not fetched and not rows
