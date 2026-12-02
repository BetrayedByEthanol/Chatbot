"""P3-F2.3a real PostgreSQL: root planning links, provenance and cycle races."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.goal_contracts import SetGoalRelationshipCommand
from persona_agent.goal_relationships import (
    set_goal_relationship,list_goal_relationships,read_goal_relationship,
)
from persona_agent.goal_state import list_goals
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from test_phase3_goals import actor,call,seed,turn,root,authorize


def roots(dsn,n):
    user,instance,_=seed(dsn)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"I want to improve my eating habits.")
    ids=[root(dsn,user,instance,conv,source,title=f"Independent goal {i}")[0] for i in range(n)]
    return user,instance,ids


def proposed(dsn,user,instance,a,b,*,kind="DEPENDS_ON",action="ADD",revision=0,
             versions=None):
    if versions is None:
        versions={g.goal_id:g.version for g in call(dsn,list_goals,actor(user),instance)}
    conv=uuid4()
    quote="Link these independent goals for planning." if action=="ADD" else "Remove this planning link."
    source=turn(dsn,user,instance,conv,quote)
    return SetGoalRelationshipCommand(instance_id=instance,expected_generation=1,
        idempotency_key=str(uuid4()),conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=quote,goal_id=a,other_goal_id=b,
        expected_goal_version=versions[a],expected_other_goal_version=versions[b],
        relationship_kind=kind,action=action,expected_relationship_version=revision)


def change(dsn,user,instance,a,b,**kwargs):
    cmd=authorize(dsn,user,instance,proposed(dsn,user,instance,a,b,**kwargs))
    return call(dsn,set_goal_relationship,actor(user),cmd),cmd


def active(dsn,user,instance):
    return call(dsn,list_goal_relationships,actor(user),instance)


def test_related_and_dependency_links_keep_independent_goals_and_history(dsn):
    user,instance,(a,b)=roots(dsn,2)
    before={g.goal_id:g for g in call(dsn,list_goals,actor(user),instance)}
    related,cmd=change(dsn,user,instance,b,a,kind="RELATED")
    assert related.action=="RELATIONSHIP_ADDED" and related.goal_version==2
    replay=call(dsn,set_goal_relationship,actor(user),cmd)
    assert replay.replayed and replay.event_id==related.event_id
    with pytest.raises(IdempotencyConflict):
        call(dsn,set_goal_relationship,actor(user),cmd.model_copy(update={"other_goal_id":uuid4()}))
    first,=active(dsn,user,instance)
    assert (first.goal_id,first.other_goal_id)==tuple(sorted((a,b)))
    assert first.version==1 and first.status=="ACTIVE" and first.evidence_status=="CURRENT"
    assert first.goal_version==first.other_goal_version==2 and first.execution_gate is False
    # Reverse RELATED is the same pair; it cannot duplicate an active edge.
    with pytest.raises(VersionConflict):
        change(dsn,user,instance,a,b,kind="RELATED",revision=1)
    dependency,_=change(dsn,user,instance,a,b)
    assert dependency.entity_id!=related.entity_id
    rows=active(dsn,user,instance)
    assert len(rows)==2
    assert {(r.relationship_kind,r.goal_id,r.other_goal_id) for r in rows}=={
        ("RELATED",*sorted((a,b))),("DEPENDS_ON",a,b)}
    removed,_=change(dsn,user,instance,a,b,kind="RELATED",action="REMOVE",revision=1)
    assert removed.action=="RELATIONSHIP_REMOVED" and removed.entity_id==related.entity_id
    retired=call(dsn,read_goal_relationship,actor(user),instance,related.entity_id)
    assert retired.status=="REMOVED" and retired.version==2 and retired.evidence_status=="CURRENT"
    assert len(active(dsn,user,instance))==1
    restored,_=change(dsn,user,instance,b,a,kind="RELATED",revision=2)
    assert restored.entity_id==related.entity_id
    after={g.goal_id:g for g in call(dsn,list_goals,actor(user),instance)}
    assert all(after[gid].version==5 for gid in (a,b))
    for gid in (a,b):
        assert after[gid].model_dump(exclude={"version"})==before[gid].model_dump(exclude={"version"})
    with psycopg.connect(dsn,autocommit=True) as conn:
        events=conn.execute(
            """SELECT payload FROM events WHERE user_id=%s AND instance_id=%s
                 AND event_type='goal.relationship.changed.v1'
                 AND payload->>'relationship_id'=%s ORDER BY stream_sequence""",
            (user,instance,str(related.entity_id))).fetchall()
        assert [p[0]["version"] for p in events]==[1,2,3]
        assert [p[0]["new_status"] for p in events]==["ACTIVE","REMOVED","ACTIVE"]
        assert all(p[0]["dispatch_authorized"] is False for p in events)
        assert all("source_quote" not in p[0] for p in events)
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)


def test_explicit_approval_scope_versions_and_root_boundary(dsn):
    user,instance,(a,b)=roots(dsn,2)
    cmd=proposed(dsn,user,instance,a,b)
    with pytest.raises(PermissionDenied):
        call(dsn,set_goal_relationship,actor(user),cmd)
    approved=authorize(dsn,user,instance,cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,set_goal_relationship,actor(user),approved.model_copy(update={"relationship_kind":"RELATED"}))
    foreign_user,foreign_instance,(foreign,)=roots(dsn,1)
    foreign_cmd=proposed(dsn,user,instance,a,foreign,versions={a:1,foreign:1})
    with pytest.raises(PermissionDenied):
        call(dsn,set_goal_relationship,actor(user),authorize(dsn,user,instance,foreign_cmd))
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"I want to improve my eating habits.")
    child,_,_=root(dsn,user,instance,conv,source,parent=a,parent_version=1)
    with pytest.raises(VersionConflict,match="version"):
        call(dsn,set_goal_relationship,actor(user),approved)
    with pytest.raises(VersionConflict,match="root"):
        change(dsn,user,instance,child,b)
    assert active(dsn,user,instance)==()
    result,_=change(dsn,user,instance,a,b)
    assert call(dsn,read_goal_relationship,actor(foreign_user),foreign_instance,result.entity_id) is None


def test_transitive_cycle_rejection_and_disjoint_endpoint_write_skew(dsn):
    user,instance,(a,b,c,d)=roots(dsn,4)
    change(dsn,user,instance,b,c)
    change(dsn,user,instance,d,a)
    # Disjoint proposed endpoint pairs, so endpoint CAS alone cannot stop
    # the cycle. Both would be acyclic on the original snapshot.
    proposals=[authorize(dsn,user,instance,proposed(dsn,user,instance,x,y))
               for x,y in ((a,b),(c,d))]
    def attempt(cmd):
        try:
            return call(dsn,set_goal_relationship,actor(user),cmd)
        except VersionConflict as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,proposals))
    assert sum(not isinstance(r,str) for r in results)==1
    assert [r for r in results if isinstance(r,str)]==["Goal dependency cycle"]
    assert len(active(dsn,user,instance))==3
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s
                 AND event_type='goal.relationship.changed.v1'""",(user,instance)).fetchone()==(3,)
        assert conn.execute(
            """SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s
                 AND command_type='goal.relationship.set.v1'""",(user,instance)).fetchone()==(3,)


def test_withdrawn_relationship_stays_in_dag_until_explicitly_removed(dsn):
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,(a,b)=roots(dsn,2)
    result,cmd=change(dsn,user,instance,a,b)
    saved=link_memory(dsn,user,instance,cmd.conversation_id,cmd.evidence_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    first,=active(dsn,user,instance)
    assert first.evidence_status=="REASSESSMENT_REQUIRED" and first.execution_gate is False
    with pytest.raises(VersionConflict,match="cycle"):
        change(dsn,user,instance,b,a)
    change(dsn,user,instance,a,b,action="REMOVE",revision=1)
    assert active(dsn,user,instance)==()
    assert call(dsn,read_goal_relationship,actor(user),instance,result.entity_id).status=="REMOVED"
    change(dsn,user,instance,b,a)
    assert len(active(dsn,user,instance))==1


def test_withdrawn_command_rolls_back_relationship_event_and_versions(dsn):
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,(a,b)=roots(dsn,2)
    cmd=authorize(dsn,user,instance,proposed(dsn,user,instance,a,b))
    saved=link_memory(dsn,user,instance,cmd.conversation_id,cmd.evidence_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    with pytest.raises(VersionConflict,match="source evidence"):
        call(dsn,set_goal_relationship,actor(user),cmd)
    assert active(dsn,user,instance)==()
    assert all(g.version==1 for g in call(dsn,list_goals,actor(user),instance))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s
                 AND event_type='goal.relationship.changed.v1'""",(user,instance)).fetchone()==(0,)
