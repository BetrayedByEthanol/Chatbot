"""Migration 0076 equivalence and same-database before/after diagnostic.

Use the actual immutable 0075 function body as reference, not a second
hand-maintained implementation. The legacy body is executed only in tests.
No runtime eligibility result is memoized or accepted across statements.
"""
import json
import os
from pathlib import Path
import re
import subprocess
from collections import Counter
from time import perf_counter_ns
from uuid import uuid4

import pytest

from test_p2f34_performance_contention import distribution


ROOT=Path(__file__).resolve().parents[1]
OLD=ROOT/"migrations/0075_approach_suitability.sql"
NEW=ROOT/"migrations/0076_suitability_basis_point_validation.sql"


def body(path):
    match=re.search(
        r"CREATE (?:OR REPLACE )?FUNCTION approach_suitability_basis_current"
        r"\(uid uuid,iid uuid,rid uuid\)\s+RETURNS boolean LANGUAGE sql AS \$\$(.*?)\$\$;",
        path.read_text(encoding="utf-8"),re.S)
    assert match is not None
    return match.group(1).strip()


def query(path):
    # Only the three exact function arguments become bound UUID parameters.
    return re.sub(r"\b(uid|iid|rid)\b",lambda m:"%("+m[0]+")s::uuid",body(path))


def test_rewrite_preserves_full_basis_predicates_and_volatility():
    old,new=body(OLD),body(NEW)
    suffix="JOIN conversation_turns ta"
    assert old.split(suffix,1)[1]==new.split(suffix,1)[1]
    assert new.count("AS MATERIALIZED")==3
    assert "f.feedback_turn_id=(SELECT newest_feedback_id FROM pinned)" in new
    assert "f.feedback_turn_id=(SELECT second_feedback_id FROM pinned)" in new
    assert new.count("FROM current_relationship_approach_feedback f")==2
    # SQL defaults to VOLATILE, as in 0075. No broader stability promise,
    # security definer, result cache or local planner policy.
    assert "RETURNS boolean LANGUAGE sql AS $$" in NEW.read_text()
    assert "SECURITY DEFINER" not in NEW.read_text()


def assert_basis(conn,user,instance,revision,expected):
    args=dict(uid=user,iid=instance,rid=revision)
    original,actual=conn.execute(
        "SELECT ("+query(OLD)+"), approach_suitability_basis_current("
        "%(uid)s::uuid,%(iid)s::uuid,%(rid)s::uuid)",args,prepare=False).fetchone()
    assert original is expected
    assert actual is original


def test_point_validation_scope_control_and_reset(dsn):
    import psycopg
    from test_p2f25_reversible_adaptation import learned,inspect,prepare,commit
    from test_p2f11_predictive_admission import set_enabled,reset
    from test_p2f23_delivered_approach import deliver
    from persona_agent.conversation_contracts import InvalidatedResponse
    from test_phase2_affect import seed

    _,user,instance,other,_,_,revision=learned(dsn)
    rid=revision["revision_id"]
    foreign,_,_=seed(dsn)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert_basis(conn,user,instance,rid,True)
        assert_basis(conn,user,instance,inspect(dsn,user,instance)[1]["revision_id"],False)
        assert_basis(conn,user,other,rid,False)
        assert_basis(conn,foreign,instance,rid,False)
        assert_basis(conn,user,instance,uuid4(),False)
        _,context=prepare(dsn,user,instance)
        assert context.approach_projection.revision_id==rid
        response=commit(dsn,user,context)
        set_enabled(dsn,user,instance,1,False)
        assert_basis(conn,user,instance,rid,False)
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)
        set_enabled(dsn,user,instance,2,True)
        assert_basis(conn,user,instance,rid,True)
        # Re-enable may restore evidence, not the old output control version.
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)
        reset(dsn,user,instance,3)
        assert_basis(conn,user,instance,rid,False)
        assert prepare(dsn,user,instance)[1].approach_projection is None


@pytest.mark.parametrize("position,kind,action",[
    (0,0,"RETRACT"),(0,2,"EXPIRE"),(1,0,"EXPIRE"),(1,2,"RETRACT"),
])
def test_either_pinned_report_or_original_source_is_required(dsn,position,kind,action):
    import psycopg
    from test_p2f25_reversible_adaptation import learned,prepare,commit
    from test_p2f23_delivered_approach import deliver
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.conversation_contracts import InvalidatedResponse

    _,user,instance,_,first,second,revision=learned(dsn)
    selected=(first,second)[position][kind]
    saved=link_memory(dsn,user,instance,selected.conversation_id,selected.turn_id)
    rid=revision["revision_id"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert_basis(conn,user,instance,rid,True)
        _,context=prepare(dsn,user,instance)
        assert context.approach_projection.revision_id==rid
        response=commit(dsn,user,context)
        invalidate(dsn,user,instance,saved,action)
        assert_basis(conn,user,instance,rid,False)
        assert prepare(dsn,user,instance)[1].approach_projection is None
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)


def numeric_plan(explain):
    """Report plan structure/cost without SQL, identifiers, filters or values."""
    root=explain["Plan"]
    kinds=Counter()
    def visit(node):
        kinds[node["Node Type"]]+=1
        for child in node.get("Plans",[]):
            visit(child)
    visit(root)
    return {
        "planning_ms":explain.get("Planning Time"),
        "execution_ms":explain.get("Execution Time"),
        "shared_hit_blocks":root.get("Shared Hit Blocks"),
        "shared_read_blocks":root.get("Shared Read Blocks"),
        "planning_buffers":{k:v for k,v in explain.get("Planning",{}).items()
                            if k in ("Shared Hit Blocks","Shared Read Blocks")},
        "node_counts":dict(kinds),
        "jit_timing":explain.get("JIT",{}).get("Timing"),
    }


def test_numeric_plan_excludes_source_values():
    plan={"Plan":{"Node Type":"Result","Filter":"private value",
                  "Shared Hit Blocks":5,"Plans":[{"Node Type":"Index Scan","Index Cond":"secret"}]},
          "Planning Time":2,"Execution Time":3}
    result=numeric_plan(plan)
    assert result["node_counts"]=={"Result":1,"Index Scan":1}
    assert result["shared_hit_blocks"]==5
    assert "private" not in json.dumps(result) and "secret" not in json.dumps(result)


@pytest.mark.skipif(not os.environ.get("P2F34A_REPORT"),
                    reason="Set P2F34A_REPORT for same-database predicate profiling")
def test_same_database_predicate_profile(dsn):
    import psycopg
    from test_p2f25_reversible_adaptation import learned

    output=Path(os.environ["P2F34A_REPORT"])
    report={
        "schema_version":1,"contract_passed":False,
        "checkout_sha":subprocess.run(["git","rev-parse","HEAD"],check=True,
                                     capture_output=True,text=True).stdout.strip(),
        "measurement":"direct legacy and replacement SQL bodies, same DB and bound UUIDs, "
                      "alternating order, unprepared statements; not end-to-end function latency",
        "environment":{},"warmups":[],"pairs":[],"plans":{},
    }
    try:
        _,user,instance,_,_,_,revision=learned(dsn)
        args=dict(uid=user,iid=instance,rid=revision["revision_id"])
        queries={"legacy":query(OLD),"point":query(NEW)}
        with psycopg.connect(dsn,autocommit=True) as conn:
            for setting in ("server_version","jit","geqo_threshold","join_collapse_limit",
                            "from_collapse_limit","shared_buffers","work_mem"):
                report["environment"][setting]=conn.execute("SHOW "+setting).fetchone()[0]
            assert_basis(conn,user,instance,args["rid"],True)
            # Same statement snapshot and configuration for all observations.
            # No owner mutation, expiry advance fixture or database-wide setting.
            with conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                conn.execute("SET LOCAL statement_timeout='60s'")
                def run(mode):
                    begin=perf_counter_ns()
                    value=conn.execute(queries[mode],args,prepare=False).fetchone()[0]
                    sample={"mode":mode,"elapsed_ms":round((perf_counter_ns()-begin)/1e6,3),
                            "current":value}
                    assert value is True
                    return sample
                for mode in ("legacy","point"):
                    report["warmups"].append(run(mode))
                for i in range(6):
                    pair={"pair":i}
                    report["pairs"].append(pair)
                    for mode in (("legacy","point") if i%2==0 else ("point","legacy")):
                        pair[mode]=run(mode)
                for mode in ("legacy","point"):
                    plan=conn.execute("EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON) "+
                                      queries[mode],args,prepare=False).fetchone()[0][0]
                    report["plans"][mode]=numeric_plan(plan)
        report["contract_passed"]=True
    finally:
        pairs=[p for p in report["pairs"] if "legacy" in p and "point" in p]
        report["attempted_pairs"]=len(report["pairs"])
        report["completed_pairs"]=len(pairs)
        report["summary"]={mode:distribution([p[mode]["elapsed_ms"] for p in pairs])
                           for mode in ("legacy","point")}
        report["paired_delta_ms"]=distribution([round(p["point"]["elapsed_ms"]-
                                                       p["legacy"]["elapsed_ms"],3) for p in pairs])
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
