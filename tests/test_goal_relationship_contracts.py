"""Goal graph contracts remain importable without PostgreSQL."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.goal_contracts import SetGoalRelationshipCommand,goal_action_approval_phrase
from persona_agent.goal_relationship_contracts import (
    MAX_ACTIVE_RELATIONSHIPS,relationship_endpoints,dependency_graph_valid,
)


def command(**changes):
    values=dict(instance_id=uuid4(),expected_generation=1,idempotency_key="relationship",
        conversation_id=uuid4(),evidence_turn_id=uuid4(),evidence_quote="Link these goals",
        goal_id=uuid4(),other_goal_id=uuid4(),expected_goal_version=1,
        expected_other_goal_version=1,relationship_kind="DEPENDS_ON",action="ADD",
        expected_relationship_version=0)
    values.update(changes)
    return SetGoalRelationshipCommand(**values)


def test_relationship_command_distinguishes_direction_and_exact_approval():
    a,b=sorted((uuid4(),uuid4()))
    assert relationship_endpoints("RELATED",b,a)==(a,b)
    assert relationship_endpoints("DEPENDS_ON",b,a)==(b,a)
    c=command(goal_id=a,other_goal_id=b)
    phrase=goal_action_approval_phrase(c)
    assert goal_action_approval_phrase(c.model_copy(update={"approval_turn_id":uuid4()}))==phrase
    for changes in ({"goal_id":b,"other_goal_id":a},{"relationship_kind":"RELATED"},
                    {"expected_other_goal_version":2},{"expected_goal_version":2},
                    {"expected_relationship_version":2},{"action":"REMOVE","expected_relationship_version":1}):
        assert goal_action_approval_phrase(c.model_copy(update=changes))!=phrase
    with pytest.raises(ValidationError):
        command(goal_id=a,other_goal_id=a)
    with pytest.raises(ValidationError):
        command(action="REMOVE")
    with pytest.raises(ValidationError):
        command(relationship_kind="PARENT")
    with pytest.raises(ValidationError):
        command(expected_relationship_version=-1)


def test_dependency_graph_validates_transitive_cycles_not_related_links():
    a,b,c,d=(uuid4() for _ in range(4))
    assert dependency_graph_valid([])
    assert dependency_graph_valid([(a,b),(a,c),(b,d),(c,d)])
    assert not dependency_graph_valid([(a,b),(b,c),(c,a)])
    assert not dependency_graph_valid([(a,b),(b,a)])
    assert not dependency_graph_valid([(a,a)])
    assert not dependency_graph_valid([(a,b),(a,b)])
    nodes=[uuid4() for _ in range(MAX_ACTIVE_RELATIONSHIPS+2)]
    edges=list(zip(nodes,nodes[1:]))
    assert dependency_graph_valid(edges[:-1])
    assert not dependency_graph_valid(edges)

def test_reachable_dependency_graph_deduplicates_diamond_and_excludes_other_components():
    from persona_agent.goal_relationship_contracts import reachable_dependency_edges
    a,b,c,d,e,f=(uuid4() for _ in range(6))
    edges=[(a,b),(a,c),(b,d),(c,d),(e,f)]
    assert set(reachable_dependency_edges(a,edges))==set(edges[:4])
    assert reachable_dependency_edges(d,edges)==()
    with pytest.raises(ValueError):
        reachable_dependency_edges(a,edges+[(f,e)])


@pytest.mark.parametrize("origin,edges,prerequisites,expected",[
    (True,(),(),("NO_PREREQUISITES","NO_PREREQUISITES")),
    (True,("CURRENT",),("SATISFIED",),("SATISFIED","ALL_PREREQUISITES_SATISFIED")),
    (True,("CURRENT","CURRENT"),("SATISFIED","WAITING"),("WAITING","PREREQUISITE_UNFINISHED")),
    (True,("CURRENT","CURRENT"),("WAITING","REASSESSMENT_REQUIRED"),
        ("REASSESSMENT_REQUIRED","PREREQUISITE_REASSESSMENT")),
    (True,("CURRENT","REASSESSMENT_REQUIRED"),("SATISFIED","SATISFIED"),
        ("REASSESSMENT_REQUIRED","RELATIONSHIP_REASSESSMENT")),
    (False,(),(),("REASSESSMENT_REQUIRED","GOAL_ORIGIN_UNVERIFIED")),
])
def test_dependency_readiness_aggregation(origin,edges,prerequisites,expected):
    from persona_agent.goal_relationship_contracts import dependency_readiness_state
    assert dependency_readiness_state(origin_current=origin,relationship_states=edges,
                                      prerequisite_states=prerequisites)==expected
