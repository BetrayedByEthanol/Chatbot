"""P2-F2.5: actual Relationship revisions, optional context and output fences."""
from datetime import timedelta
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.approach_suitability import (
    supported_choice,request_context,inspect_approach_suitability,
)
from persona_agent.conversation import (
    prepare_text_context,commit_text_response,lookup_response,
)
from persona_agent.conversation_contracts import ModelReply,StaleHistoricalContext,InvalidatedResponse
from persona_agent.relationship_state import read_relationship_state
from persona_agent.runtime import PermissionDenied
from test_phase2_affect import actor,call,seed,turn,register,tick
from test_p2f11_predictive_admission import set_enabled,reset
from test_p2f23_delivered_approach import generate,deliver,observe
from test_p2f24_feedback_attribution import read as read_feedback
from workflow_evidence_helpers import link_memory,invalidate


# Keep the real owner/observer and rollback tests, without unrelated
# suite history inflating suitability queries and outbox processing.
@pytest.fixture(scope="module")
def dsn(isolated_module_dsn):
    return isolated_module_dsn


REQUEST="Explain rain."
HOWTO="How do I plant basil?"
HINT="Optional tentative presentation guidance for this exact request"


def vote(target="RESPONSE_LENGTH",outcome="POSITIVE",direction="NONE",
         band="SHORT",structure="NUMBERED_LIST",status="ATTRIBUTED"):
    return dict(conversation_id=uuid4(),response_sha256=uuid4().hex,
                reported_target=target,outcome=outcome,direction=direction,
                length_band=band,structure=structure,attribution_status=status)


@pytest.mark.parametrize("target,outcome,direction,band,structure,expected",[
    ("RESPONSE_LENGTH","POSITIVE","NONE","SHORT","UNKNOWN","SHORT"),
    ("RESPONSE_LENGTH","POSITIVE","NONE","MEDIUM","UNKNOWN","MEDIUM"),
    ("RESPONSE_LENGTH","POSITIVE","NONE","LONG","UNKNOWN","LONG"),
    ("RESPONSE_LENGTH","NEGATIVE","SHORTER","LONG","UNKNOWN","MEDIUM"),
    ("RESPONSE_LENGTH","NEGATIVE","SHORTER","MEDIUM","UNKNOWN","SHORT"),
    ("RESPONSE_LENGTH","NEGATIVE","SHORTER","SHORT","UNKNOWN",None),
    ("RESPONSE_LENGTH","NEGATIVE","LONGER","SHORT","UNKNOWN","MEDIUM"),
    ("RESPONSE_LENGTH","NEGATIVE","LONGER","MEDIUM","UNKNOWN","LONG"),
    ("RESPONSE_LENGTH","NEGATIVE","LONGER","LONG","UNKNOWN",None),
    ("RESPONSE_STRUCTURE","POSITIVE","NONE","SHORT","NUMBERED_LIST","NUMBERED_LIST"),
    ("RESPONSE_STRUCTURE","POSITIVE","NONE","SHORT","NO_NUMBERED_LIST","NO_NUMBERED_LIST"),
    ("RESPONSE_STRUCTURE","NEGATIVE","NONE","SHORT","NUMBERED_LIST","NO_NUMBERED_LIST"),
    ("RESPONSE_STRUCTURE","POSITIVE","NONE","SHORT","UNKNOWN",None),
    ("RESPONSE_STRUCTURE","NEGATIVE","NONE","SHORT","NO_NUMBERED_LIST",None),
])
def test_bounded_pair_policy(target,outcome,direction,band,structure,expected):
    a=vote(target,outcome,direction,band,structure)
    b=vote(target,outcome,direction,band,structure)
    assert supported_choice(a,b)==expected
    assert supported_choice(a,None) is None


@pytest.mark.parametrize("change",[
    {"length_band":"LONG"},{"outcome":"NEGATIVE","direction":"SHORTER"},
    {"attribution_status":"UNKNOWN"},{"attribution_status":"CONTRADICTORY"},
    {"reported_target":"RESPONSE_STRUCTURE"},
])
def test_conflicting_or_unknown_pair_abstains(change):
    assert supported_choice(vote(),dict(vote(),**change)) is None


def test_repeated_delivery_or_conversation_is_not_independent_support():
    a=vote()
    assert supported_choice(a,dict(vote(),conversation_id=a["conversation_id"])) is None
    assert supported_choice(a,dict(vote(),response_sha256=a["response_sha256"])) is None


@pytest.mark.parametrize("text",["Hello.","Explain rain briefly.","Explain rain in detail.",
                                 "How do I plant basil? Use numbered steps.","What did I say?"])
def test_unqualified_requests_skip_projection(text):
    assert request_context(text) is None


def test_exact_context_is_not_category_wide():
    assert request_context(REQUEST)[0]=="EXPLANATION_REQUEST"
    assert request_context(HOWTO)[0]=="HOW_TO_REQUEST"
    assert request_context(REQUEST)!=request_context("Explain snow.")
    assert request_context(REQUEST)!=request_context("explain rain.")


def start(dsn):
    consumers=register(dsn)
    user,instance,other=seed(dsn,second=True)
    set_enabled(dsn,user,instance,0,True)
    return consumers,user,instance,other


def inspect(dsn,user,instance):
    return call(dsn,inspect_approach_suitability,actor(user),instance)


def prepare(dsn,user,instance,request=REQUEST,*,max_chars=12000):
    source=turn(dsn,user,instance,uuid4(),request)
    context=call(dsn,prepare_text_context,actor(user),source.turn_id,max_context_chars=max_chars)
    return source,context


def commit(dsn,user,context,text="Rain forms when condensed water droplets fall."):
    return call(dsn,commit_text_response,actor(user),context,
                ModelReply(model_id="suitability-fixture",text=text),model_generated=True)


def unadapted(dsn,user,instance,text,request=REQUEST):
    source,context=prepare(dsn,user,instance,request)
    assert context.approach_projection is None
    response=commit(dsn,user,context,text)
    deliver(dsn,user,response)
    assert observe(dsn,user,instance,response) is not None
    return source,response


def feedback(dsn,user,instance,source,text="That was the right length."):
    return turn(dsn,user,instance,source.conversation_id,text)


def episode(dsn,consumers,user,instance,text,report="That was the right length.",request=REQUEST):
    source,response=unadapted(dsn,user,instance,text,request)
    later=feedback(dsn,user,instance,source,report)
    assert tick(dsn,consumers).retry_pending==0
    assert read_feedback(dsn,user,instance,later) is not None
    return source,response,later


def learned(dsn,*,request=REQUEST,report="That was the right length.",
            texts=("Rain falls from clouds.","Water droplets fall when heavy enough.")):
    consumers,user,instance,other=start(dsn)
    first=episode(dsn,consumers,user,instance,texts[0],report,request)
    second=episode(dsn,consumers,user,instance,texts[1],report,request)
    revision=inspect(dsn,user,instance)[0]
    assert revision["choice"] is not None and revision["usable"]
    return consumers,user,instance,other,first,second,revision


def test_candidate_query_uses_point_validation():
    from scripts.ci_suitability_profile import query_pair, runtime_candidate_query, OLD, NEW
    queries=query_pair()
    assert runtime_candidate_query()==queries["point"]
    assert queries["point"].count(NEW)==1 and OLD not in queries["point"]
    assert queries["point"].replace(NEW,OLD,1)==queries["canonical"]


def test_candidate_rows_preserve_order_and_live_eligibility(dsn):
    """Compare complete ordered results against the canonical view.

    Use real attributed feedback; never filter invalid rows before the
    latest-pair selection. Each comparison uses one read-only snapshot,
    with sources far from time-dependent expiry boundaries.
    """
    from psycopg.rows import dict_row
    from scripts.ci_suitability_profile import query_pair
    from persona_agent.approach_suitability import CANDIDATE_LIMIT

    consumers,user,instance,other=start(dsn)
    held,_=unadapted(dsn,user,instance,"Rain can fall from many types of clouds.")
    first=episode(dsn,consumers,user,instance,"Rain falls from clouds.")
    second=episode(dsn,consumers,user,instance,"Water droplets fall.")
    queries=query_pair()
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        generation=conn.execute(
            "SELECT reset_generation FROM relationship_approach_feedback WHERE feedback_turn_id=%s",
            (second[2].turn_id,)).fetchone()["reset_generation"]

        def compare(uid=user,iid=instance):
            args=(uid,iid,generation,"RESPONSE_LENGTH",CANDIDATE_LIMIT+1,
                  request_context(REQUEST)[0],REQUEST)
            with conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                original=conn.execute(queries["canonical"],args,prepare=False).fetchall()
                actual=conn.execute(queries["point"],args,prepare=False).fetchall()
                assert actual==original
                return actual

        def check(ids,flags,count):
            rows=compare()
            assert [r["feedback_turn_id"] for r in rows]==ids
            assert [r["current"] for r in rows]==flags
            assert all(r["candidate_count"]==count for r in rows)
            return rows

        pair=[second[2].turn_id,first[2].turn_id]
        check(pair,[True,True],2)
        assert compare(iid=other)==[]
        foreign,_,_=seed(dsn)
        assert compare(uid=foreign)==[]

        later=feedback(dsn,user,instance,held,"That answer was both too long and too short.")
        assert tick(dsn,consumers).retry_pending==0
        ids=[later.turn_id,second[2].turn_id]
        rows=check(ids,[True,True],3)
        assert rows[0]["attribution_status"]=="CONTRADICTORY"
        assert inspect(dsn,user,instance)[0]["choice"] is None

        set_enabled(dsn,user,instance,1,False)
        check(ids,[False,False],3)
        set_enabled(dsn,user,instance,2,True)
        check(ids,[True,True],3)

        # The invalid newest raw candidate remains first; the older valid
        # report must not slide into its place.
        saved=link_memory(dsn,user,instance,later.conversation_id,later.turn_id)
        invalidate(dsn,user,instance,saved,"RETRACT")
        check(ids,[False,True],3)
        saved=link_memory(dsn,user,instance,second[0].conversation_id,second[0].turn_id)
        invalidate(dsn,user,instance,saved,"EXPIRE")
        check(ids,[False,False],3)
        assert prepare(dsn,user,instance)[1].approach_projection is None

        # Reset must invalidate a previously eligible raw candidate, not
        # merely recheck two that have already lost their evidence.
        fourth=episode(dsn,consumers,user,instance,"Cloud droplets fall to the ground.")
        ids=[fourth[2].turn_id,later.turn_id]
        check(ids,[True,False],4)
        reset(dsn,user,instance,3)
        check(ids,[False,False],4)


def test_candidate_overflow_suppresses_even_a_favorable_pair(dsn,monkeypatch):
    from persona_agent import approach_suitability
    consumers,user,instance,_=start(dsn)
    held,_=unadapted(dsn,user,instance,"Rain is made of falling water.")
    episode(dsn,consumers,user,instance,"Rain falls from clouds.")
    episode(dsn,consumers,user,instance,"Water droplets fall.")
    assert inspect(dsn,user,instance)[0]["usable"]
    # Exercise the actual owner overflow branch with three independent
    # positive reports instead of constructing 65 artificial rows.
    assert approach_suitability.CANDIDATE_LIMIT==64
    monkeypatch.setattr(approach_suitability,"CANDIDATE_LIMIT",2)
    later=feedback(dsn,user,instance,held)
    assert tick(dsn,consumers).retry_pending==0
    newest=inspect(dsn,user,instance)[0]
    assert newest["version"]==3 and newest["choice"] is None
    assert newest["newest_feedback_id"]==later.turn_id
    assert newest["second_feedback_id"] is None
    assert not any(row["usable"] for row in inspect(dsn,user,instance))
    assert prepare(dsn,user,instance)[1].approach_projection is None


def test_real_owner_revisions_and_controlled_output(dsn):
    consumers,user,instance,other=start(dsn)
    assert inspect(dsn,user,instance)==()
    first=episode(dsn,consumers,user,instance,"Rain falls from clouds.")
    v1=inspect(dsn,user,instance)[0]
    assert v1["version"]==1 and v1["choice"] is None and not v1["usable"]
    second=episode(dsn,consumers,user,instance,"Water droplets fall when heavy enough.")
    v2,v1_after=inspect(dsn,user,instance)
    assert v2["version"]==2 and v2["choice"]=="SHORT" and v2["usable"]
    assert v1_after==v1
    assert v2["newest_feedback_id"]==second[2].turn_id
    assert v2["second_feedback_id"]==first[2].turn_id
    assert call(dsn,read_relationship_state,actor(user),instance).preferences==()
    assert inspect(dsn,user,other)==()
    foreign,_,_=seed(dsn)
    with pytest.raises(PermissionDenied):
        inspect(dsn,foreign,instance)
    source,context=prepare(dsn,user,instance)
    projection=context.approach_projection
    assert projection is not None and projection.revision_id==v2["revision_id"]
    assert HINT in context.messages[0].content and "Prefer a concise, complete answer" in projection.text
    assert projection.fence==context.predictive_fence
    assert set(projection.fence.source_turn_ids)=={
        first[0].turn_id,first[2].turn_id,second[0].turn_id,second[2].turn_id,source.turn_id}
    assert projection.fence.next_expiry<=v2["expires_at"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        at=conn.execute("SELECT created_at FROM conversation_turns WHERE turn_id=%s",
                        (first[2].turn_id,)).fetchone()[0]
        assert v2["expires_at"]==at+timedelta(days=30)
    response=commit(dsn,user,context)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT approach_revision_id,approach_turn_id,
                                       response_lineage_current(response_id,user_id,instance_id)
                                FROM conversation_response_lineage WHERE response_id=%s""",
                            (response.response_id,)).fetchone()==(v2["revision_id"],source.turn_id,True)
    assert deliver(dsn,user,response).delivery_status=="DELIVERED"
    assert call(dsn,lookup_response,actor(user),source.turn_id).response_id==response.response_id
    assert observe(dsn,user,instance,response) is None
    # Positive feedback on adapted output is not independent F2.3 evidence.
    after=feedback(dsn,user,instance,source)
    assert tick(dsn,consumers).retry_pending==0
    assert read_feedback(dsn,user,instance,after) is None
    assert len(inspect(dsn,user,instance))==2
    assert prepare(dsn,user,instance,"Explain snow.")[1].approach_projection is None
    assert prepare(dsn,user,instance,"Explain rain in detail.")[1].approach_projection is None
    # A small total budget does not necessarily mean insufficient remaining
    # room. Check the actual contract: no displacement or budget overflow.
    bounded_source,bounded=prepare(dsn,user,instance,max_chars=512)
    assert bounded.messages[-1].role=="user"
    assert bounded.messages[-1].content==REQUEST
    assert sum(len(message.content) for message in bounded.messages)<=512
    if bounded.approach_projection is not None:
        assert bounded.approach_projection.text in bounded.messages[0].content
        assert bounded.approach_projection.revision_id==v2["revision_id"]

    # Exercise the optional contribution's remaining-room boundary directly
    # on the same eligible request. A larger allowance must still work;
    # otherwise the abstention assertion could pass on missing evidence.
    from psycopg.rows import dict_row
    from persona_agent.approach_suitability import prepare_approach_projection
    with psycopg.connect(dsn,row_factory=dict_row) as conn, conn.cursor() as cur:
        allowed=prepare_approach_projection(
            cur,user,instance,bounded_source.turn_id,REQUEST,max_chars=360)
        assert allowed is not None and allowed.revision_id==v2["revision_id"]
        assert prepare_approach_projection(
            cur,user,instance,bounded_source.turn_id,REQUEST,max_chars=219) is None


@pytest.mark.parametrize("report,request_text,texts,choice",[
    ("The numbered steps made it easier to follow.",HOWTO,
     ("1. Sow seeds.\n2. Water gently.","1. Prepare soil.\n2. Plant seeds."),"NUMBERED_LIST"),
    ("The numbered steps made it harder to follow.",HOWTO,
     ("1. Sow seeds.\n2. Water gently.","1. Prepare soil.\n2. Plant seeds."),"NO_NUMBERED_LIST"),
    ("That was too long.",REQUEST,("Water condenses. "*60,"Rain comes from clouds. "*45),"MEDIUM"),
    ("That was too short.",REQUEST,("Rain falls.","Water falls from clouds."),"MEDIUM"),
])
def test_real_repeated_reports_select_bounded_choice(dsn,report,request_text,texts,choice):
    consumers,user,instance,_,first,second,revision=learned(dsn,request=request_text,report=report,texts=texts)
    assert revision["choice"]==choice
    source,context=prepare(dsn,user,instance,request_text)
    assert context.approach_projection is not None
    assert context.approach_projection.revision_id==revision["revision_id"]
    response=commit(dsn,user,context)
    assert deliver(dsn,user,response).delivery_status=="DELIVERED"


@pytest.mark.parametrize("case",["UNKNOWN","CONTENT","TASK","REPEATED_TEXT","DIFFERENT_CONTEXT","CONTRADICTORY"])
def test_insufficient_or_noncomparable_feedback_never_adapts(dsn,case):
    consumers,user,instance,_=start(dsn)
    episode(dsn,consumers,user,instance,"Rain falls from clouds.")
    report={"UNKNOWN":"Thanks.","CONTENT":"That explanation was correct.",
            "TASK":"The steps worked.","CONTRADICTORY":"That answer was both too long and too short."}.get(
                case,"That was the right length.")
    episode(dsn,consumers,user,instance,
            "Rain falls from clouds." if case=="REPEATED_TEXT" else "Water droplets fall.",
            report,"Explain snow." if case=="DIFFERENT_CONTEXT" else REQUEST)
    assert not any(row["usable"] for row in inspect(dsn,user,instance))
    assert prepare(dsn,user,instance)[1].approach_projection is None


@pytest.mark.parametrize("boundary",["PREPARED","GENERATED"])
def test_new_conflicting_owner_revision_fences_prior_response(dsn,boundary):
    consumers,user,instance,_=start(dsn)
    # Third actual output is delivered before a suitable pair is formed.
    # A different positive length report later conflicts without a negative
    # ingress notice; this exercises the exact owner-version fence.
    held,_=unadapted(dsn,user,instance,"Rain can form in many ways. "*50)
    episode(dsn,consumers,user,instance,"Rain falls from clouds.")
    episode(dsn,consumers,user,instance,"Water droplets fall.")
    source,context=prepare(dsn,user,instance)
    assert context.approach_projection is not None
    if boundary=="GENERATED":
        response=commit(dsn,user,context)
    later=feedback(dsn,user,instance,held)
    assert tick(dsn,consumers).retry_pending==0
    newest=inspect(dsn,user,instance)[0]
    assert newest["choice"] is None and newest["version"]==3
    assert not any(row["usable"] for row in inspect(dsn,user,instance))
    assert prepare(dsn,user,instance)[1].approach_projection is None
    if boundary=="GENERATED":
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)
    else:
        with pytest.raises(StaleHistoricalContext):
            commit(dsn,user,context)


def test_adapted_reply_objection_vetoes_immediately_then_fresh_pair_can_reverse(dsn):
    consumers,user,instance,_,first,second,revision=learned(dsn)
    source,context=prepare(dsn,user,instance)
    assert context.approach_projection is not None
    response=commit(dsn,user,context)
    deliver(dsn,user,response)
    other,stale=prepare(dsn,user,instance)
    assert stale.approach_projection is not None
    correction=feedback(dsn,user,instance,source,"That was too short.")
    # No observer tick: the direct objection is already effective.
    assert not inspect(dsn,user,instance)[0]["usable"]
    assert prepare(dsn,user,instance)[1].approach_projection is None
    with pytest.raises(StaleHistoricalContext):
        commit(dsn,user,stale)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT response_id,requires_fresh_pair FROM relationship_approach_corrections
                               WHERE source_turn_id=%s""",(correction.turn_id,)).fetchone()==(response.response_id,True)
    assert tick(dsn,consumers).retry_pending==0
    assert read_feedback(dsn,user,instance,correction) is None
    episode(dsn,consumers,user,instance,"Rain is liquid precipitation. "*12)
    assert prepare(dsn,user,instance)[1].approach_projection is None
    episode(dsn,consumers,user,instance,"Cloud droplets grow until gravity brings them down. "*8)
    latest=inspect(dsn,user,instance)[0]
    assert latest["choice"]=="MEDIUM" and latest["usable"] and latest["version"]==4
    assert prepare(dsn,user,instance)[1].approach_projection is not None
    assert not any(row["usable"] for row in inspect(dsn,user,instance)[1:])


def test_explicit_preference_precedence_before_and_after_observer(dsn):
    consumers,user,instance,_,_,_,revision=learned(
        dsn,texts=("Water condenses in clouds. "*40,"Water droplets form and fall. "*40))
    assert revision["choice"]=="LONG"
    source,context=prepare(dsn,user,instance)
    assert context.approach_projection is not None
    turn(dsn,user,instance,uuid4(),"Please keep replies short.")
    assert not inspect(dsn,user,instance)[0]["usable"]
    with pytest.raises(StaleHistoricalContext):
        commit(dsn,user,context)
    assert tick(dsn,consumers).retry_pending==0
    _,fresh=prepare(dsn,user,instance)
    assert fresh.approach_projection is None
    assert "Explicit user preference: response length short." in fresh.messages[0].content


@pytest.mark.parametrize("action",["DISABLE","TOGGLE","RESET"])
@pytest.mark.parametrize("boundary",["PREPARED","GENERATED"])
def test_control_changes_invalidate_prepared_or_generated_adaptation(dsn,action,boundary):
    consumers,user,instance,_,_,_,revision=learned(dsn)
    source,context=prepare(dsn,user,instance)
    assert context.approach_projection is not None
    if boundary=="GENERATED":
        response=commit(dsn,user,context)
    if action=="RESET":
        reset(dsn,user,instance,1)
    else:
        set_enabled(dsn,user,instance,1,False)
        if action=="TOGGLE":
            set_enabled(dsn,user,instance,2,True)
    if boundary=="GENERATED":
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)
    else:
        with pytest.raises(StaleHistoricalContext):
            commit(dsn,user,context)
    _,fresh=prepare(dsn,user,instance)
    assert (fresh.approach_projection is not None)==(action=="TOGGLE")
    if action=="TOGGLE":
        assert fresh.approach_projection.fence.control_version==3
        assert fresh.approach_projection.revision_id==revision["revision_id"]


@pytest.mark.parametrize("which",["ORIGINAL","FEEDBACK"])
@pytest.mark.parametrize("change",["RETRACT","EXPIRE"])
def test_either_support_source_loss_suppresses_revision_and_delivery(dsn,which,change):
    consumers,user,instance,_,first,second,revision=learned(dsn)
    selected=first[0] if which=="ORIGINAL" else first[2]
    saved=link_memory(dsn,user,instance,selected.conversation_id,selected.turn_id)
    source,context=prepare(dsn,user,instance)
    assert context.approach_projection is not None
    response=commit(dsn,user,context)
    invalidate(dsn,user,instance,saved,change)
    assert not any(row["usable"] for row in inspect(dsn,user,instance))
    assert prepare(dsn,user,instance)[1].approach_projection is None
    with pytest.raises(InvalidatedResponse):
        deliver(dsn,user,response)
    with pytest.raises(InvalidatedResponse):
        call(dsn,lookup_response,actor(user),source.turn_id)


def test_owner_failure_rolls_back_suitability_and_attribution(dsn,monkeypatch):
    from persona_agent import approach_suitability
    consumers,user,instance,_=start(dsn)
    episode(dsn,consumers,user,instance,"Rain falls.")
    source,_=unadapted(dsn,user,instance,"Water droplets fall.")
    later=feedback(dsn,user,instance,source)
    original=approach_suitability.require_suitability_basis
    def stale(cur,uid,iid,rid):
        original(cur,uid,iid,rid)
        raise StaleHistoricalContext("injected stale suitability")
    monkeypatch.setattr(approach_suitability,"require_suitability_basis",stale)
    assert tick(dsn,consumers).retry_pending==1
    assert len(inspect(dsn,user,instance))==1
    assert read_feedback(dsn,user,instance,later) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM events WHERE causation_id=%s
                               AND event_type='relationship.approach_suitability.revised.v1'""",
                            (later.event_id,)).fetchone()==(0,)
        conn.execute("""UPDATE event_deliveries SET eligible_at=clock_timestamp()-interval '1 second'
                        WHERE consumer_id=%s AND event_id=%s AND status='RETRY_PENDING'""",
                     (consumers[1],later.event_id))
    monkeypatch.setattr(approach_suitability,"require_suitability_basis",original)
    assert tick(dsn,consumers).retry_pending==0
    assert inspect(dsn,user,instance)[0]["usable"]
    assert read_feedback(dsn,user,instance,later) is not None
