"""F3.4b equivalence and paired diagnostics for exact attributed feedback.

Canonical views remain the reference. All positive evidence is created
through the real owners, not injected into feedback or observation tables.
"""
import json
import os
from pathlib import Path
import re
import subprocess
from time import perf_counter_ns
from uuid import uuid4

import pytest

from test_p2f34_performance_contention import distribution
from test_p2f34a_suitability_point_validation import body,query,numeric_plan


ROOT=Path(__file__).resolve().parents[1]
VIEWS=ROOT/"migrations/0074_approach_feedback_attribution.sql"
PREVIOUS=ROOT/"migrations/0076_suitability_basis_point_validation.sql"
REPAIR=ROOT/"migrations/0077_feedback_point_validation.sql"

CANONICAL="""SELECT f.* FROM current_relationship_approach_feedback f
             WHERE f.user_id=%(uid)s::uuid AND f.instance_id=%(iid)s::uuid
               AND f.feedback_turn_id=%(fid)s::uuid"""
INSTALLED="""SELECT f.* FROM approach_feedback_point_current(
             %(uid)s::uuid,%(iid)s::uuid,%(fid)s::uuid) f"""


def point_body():
    sql=REPAIR.read_text(encoding="utf-8")
    match=re.search(r"CREATE FUNCTION approach_feedback_point_current"
                    r"\(uid uuid,iid uuid,fid uuid\)\s+"
                    r"RETURNS SETOF current_relationship_approach_feedback LANGUAGE sql AS \$\$(.*?)\$\$;",
                    sql,re.S)
    assert match
    return match[1].strip()


def point_query():
    return re.sub(r"\b(uid|iid|fid)\b",lambda m:"%("+m[0]+")s::uuid",point_body())


def compact(sql):
    return " ".join(sql.split())


def view_body(name):
    match=re.search("CREATE VIEW "+name+r" AS\n(.*?);",
                    VIEWS.read_text(encoding="utf-8"),re.S)
    assert match
    return match[1]


def test_point_path_preserves_canonical_join_and_predicate_contract():
    """Guard against future divergence between the point and canonical views."""
    context=view_body("current_approach_feedback_context")
    expected=context.replace("JOIN current_delivered_approach_evidence o","JOIN delivered o")
    expected=expected.replace("WHERE predictive_sources_current",
        "WHERE t.user_id=uid AND t.instance_id=iid AND t.turn_id=fid AND predictive_sources_current")
    final=view_body("current_relationship_approach_feedback")
    final=final.replace("FROM relationship_approach_feedback f","FROM pinned_feedback f")
    final=final.replace("JOIN current_approach_feedback_context c","JOIN feedback_context c")
    current=compact(point_body())
    assert compact(expected) in current
    assert compact(final) in current
    assert "o.response_id=(SELECT response_id FROM pinned_feedback)" in current
    assert "FROM current_delivered_approach_evidence o" in current
    assert current.count("AS MATERIALIZED")==3
    assert body(PREVIOUS).split("JOIN conversation_turns ta",1)[1]==body(REPAIR).split(
        "JOIN conversation_turns ta",1)[1]
    assert body(REPAIR).count("FROM approach_feedback_point_current(uid,iid,")==2
    assert "SECURITY DEFINER" not in REPAIR.read_text(encoding="utf-8")


def assert_point(conn,user,instance,feedback_id,expected):
    args=dict(uid=user,iid=instance,fid=feedback_id)
    # Compare every returned field, not just a Boolean. Scope and ID
    # uniqueness constrain each side to zero or one row.
    original=conn.execute(CANONICAL,args,prepare=False).fetchall()
    repaired=conn.execute(INSTALLED,args,prepare=False).fetchall()
    assert len(original)==expected
    assert repaired==original


def assert_basis(conn,user,instance,rid,expected):
    args=dict(uid=user,iid=instance,rid=rid)
    original,current=conn.execute(
        "SELECT ("+query(PREVIOUS)+"), approach_suitability_basis_current("
        "%(uid)s::uuid,%(iid)s::uuid,%(rid)s::uuid)",args,prepare=False).fetchone()
    assert original is expected and current is original


def test_point_rows_scope_control_and_generation(dsn):
    import psycopg
    from test_phase2_affect import seed
    from test_p2f25_reversible_adaptation import learned,prepare,commit
    from test_p2f11_predictive_admission import set_enabled,reset
    from test_p2f23_delivered_approach import deliver
    from persona_agent.conversation_contracts import InvalidatedResponse

    _,user,instance,other,first,second,revision=learned(dsn)
    ids=[first[2].turn_id,second[2].turn_id]
    foreign,_,_=seed(dsn)
    rid=revision["revision_id"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        for fid in ids:
            assert_point(conn,user,instance,fid,1)
        for uid,iid,fid in ((foreign,instance,ids[0]),(user,other,ids[0]),
                            (user,instance,uuid4()),(user,instance,None),
                            (user,instance,first[0].turn_id)):
            assert_point(conn,uid,iid,fid,0)
        assert_basis(conn,user,instance,rid,True)
        _,context=prepare(dsn,user,instance)
        assert context.approach_projection.revision_id==rid
        response=commit(dsn,user,context)
        set_enabled(dsn,user,instance,1,False)
        for fid in ids:
            assert_point(conn,user,instance,fid,0)
        assert_basis(conn,user,instance,rid,False)
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)
        set_enabled(dsn,user,instance,2,True)
        for fid in ids:
            assert_point(conn,user,instance,fid,1)
        assert_basis(conn,user,instance,rid,True)
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)
        reset(dsn,user,instance,3)
        for fid in ids:
            assert_point(conn,user,instance,fid,0)
        assert_basis(conn,user,instance,rid,False)


@pytest.mark.parametrize("position,kind,action",[
    (0,0,"RETRACT"),(0,2,"EXPIRE"),(1,0,"EXPIRE"),(1,2,"RETRACT"),
])
def test_point_rows_require_both_feedback_and_delivered_source(dsn,position,kind,action):
    import psycopg
    from test_p2f25_reversible_adaptation import learned,prepare,commit
    from test_p2f23_delivered_approach import deliver
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.conversation_contracts import InvalidatedResponse

    _,user,instance,_,first,second,revision=learned(dsn)
    pair=(first,second)
    selected=pair[position][kind]
    saved=link_memory(dsn,user,instance,selected.conversation_id,selected.turn_id)
    rid=revision["revision_id"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        for item in pair:
            assert_point(conn,user,instance,item[2].turn_id,1)
        _,context=prepare(dsn,user,instance)
        response=commit(dsn,user,context)
        invalidate(dsn,user,instance,saved,action)
        assert_point(conn,user,instance,pair[position][2].turn_id,0)
        assert_point(conn,user,instance,pair[1-position][2].turn_id,1)
        assert_basis(conn,user,instance,rid,False)
        assert prepare(dsn,user,instance)[1].approach_projection is None
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)


def test_point_read_does_not_promote_nonpresentation_feedback(dsn):
    import psycopg
    from test_p2f25_reversible_adaptation import start,episode,inspect,prepare
    consumers,user,instance,_=start(dsn)
    item=episode(dsn,consumers,user,instance,"Rain falls from clouds.",
                 report="That explanation was correct.")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert_point(conn,user,instance,item[2].turn_id,1)
        args=dict(uid=user,iid=instance,fid=item[2].turn_id)
        assert conn.execute("SELECT reported_target FROM ("+INSTALLED+") f",
                            args).fetchone()==("CONTENT_ACCURACY",)
    assert not any(r["usable"] for r in inspect(dsn,user,instance))
    assert prepare(dsn,user,instance)[1].approach_projection is None


@pytest.mark.skipif(not os.environ.get("P2F34B_REPORT"),
                    reason="Set P2F34B_REPORT for isolated feedback point profiling")
def test_individual_feedback_and_basis_profile(dsn):
    import psycopg
    from test_p2f25_reversible_adaptation import learned

    output=Path(os.environ["P2F34B_REPORT"])
    report={
        "schema_version":1,"contract_passed":False,
        "checkout_sha":subprocess.run(["git","rev-parse","HEAD"],check=True,
                                     capture_output=True,text=True).stdout.strip(),
        "measurement":"six alternating pairs, same read-only repeatable-read snapshot, "
                      "unprepared statements, complete row or Boolean equivalence",
        "environment":{},"comparisons":{},"component_probes":{},
    }
    try:
        _,user,instance,_,first,second,revision=learned(dsn)
        with psycopg.connect(dsn,autocommit=True) as conn:
            for setting in ("server_version","jit","geqo_threshold","join_collapse_limit",
                            "from_collapse_limit","shared_buffers","work_mem"):
                report["environment"][setting]=conn.execute("SHOW "+setting).fetchone()[0]
            args=dict(uid=user,iid=instance,fid=second[2].turn_id,rid=revision["revision_id"])
            assert_point(conn,user,instance,args["fid"],1)
            assert_basis(conn,user,instance,args["rid"],True)
            with conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                conn.execute("SET LOCAL statement_timeout='60s'")
                def timed(sql,bind):
                    begin=perf_counter_ns()
                    rows=conn.execute(sql,bind,prepare=False).fetchall()
                    return rows,round((perf_counter_ns()-begin)/1e6,3)

                def paired(name,queries,expected):
                    record={"warmups":[],"pairs":[],"plans":{}}
                    report["comparisons"][name]=record
                    for mode in ("legacy","point"):
                        rows,ms=timed(queries[mode],args)
                        assert rows==expected
                        record["warmups"].append({"mode":mode,"elapsed_ms":ms})
                    for i in range(6):
                        pair={"pair":i}
                        record["pairs"].append(pair)
                        for mode in (("legacy","point") if i%2==0 else ("point","legacy")):
                            rows,ms=timed(queries[mode],args)
                            assert rows==expected
                            pair[mode]={"elapsed_ms":ms}
                    for mode in ("legacy","point"):
                        plan=conn.execute("EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON) "+
                                          queries[mode],args,prepare=False).fetchone()[0][0]
                        record["plans"][mode]=numeric_plan(plan)

                expected=conn.execute(CANONICAL,args,prepare=False).fetchall()
                assert len(expected)==1
                paired("feedback_direct_body",{"legacy":CANONICAL,"point":point_query()},expected)
                paired("feedback_installed_function",{"legacy":CANONICAL,"point":INSTALLED},expected)
                paired("basis_direct_body",{"legacy":query(PREVIOUS),"point":query(REPAIR)},[(True,)])
                # Isolate existing lower-level checks without changing or
                # deleting them. These separate timings overlap logically
                # and must not be added as a decomposition of response cost.
                gen=conn.execute("SELECT reset_generation FROM relationship_approach_feedback "
                                 "WHERE feedback_turn_id=%s",(args["fid"],)).fetchone()[0]
                binds=dict(args,gen=gen,sid=second[0].turn_id,response=second[1].response_id)
                probes={
                    "delivered_observation":(
                        "SELECT EXISTS(SELECT 1 FROM current_delivered_approach_evidence "
                        "WHERE user_id=%(uid)s AND instance_id=%(iid)s AND response_id=%(response)s)"),
                    "feedback_source":(
                        "SELECT predictive_sources_current(%(uid)s,%(iid)s,%(gen)s,ARRAY[%(fid)s]::uuid[])"),
                    "original_source":(
                        "SELECT predictive_sources_current(%(uid)s,%(iid)s,%(gen)s,ARRAY[%(sid)s]::uuid[])"),
                    "raw_response_lineage":(
                        "SELECT response_raw_lineage_current(%(response)s,%(uid)s,%(iid)s)"),
                    "entity_response_lineage":(
                        "SELECT response_entity_lineage_current(%(response)s,%(uid)s,%(iid)s)"),
                }
                for name,sql in probes.items():
                    rows,_=timed(sql,binds)
                    assert rows==[(True,)]
                    samples=[]
                    for _ in range(6):
                        rows,ms=timed(sql,binds)
                        assert rows==[(True,)]
                        samples.append(ms)
                    report["component_probes"][name]={"samples_ms":samples,
                                                      "summary":distribution(samples)}
        report["contract_passed"]=True
    finally:
        for record in report["comparisons"].values():
            matched=[p for p in record["pairs"] if "legacy" in p and "point" in p]
            record["attempted_pairs"]=len(record["pairs"])
            record["completed_pairs"]=len(matched)
            record["summary"]={mode:distribution([p[mode]["elapsed_ms"] for p in matched])
                               for mode in ("legacy","point")}
            record["paired_delta_ms"]=distribution([round(p["point"]["elapsed_ms"]-
                                                           p["legacy"]["elapsed_ms"],3) for p in matched])
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
