"""Pure bounded graph validation for Goal-owned planning relationships."""
from collections import defaultdict,deque

MAX_ACTIVE_RELATIONSHIPS=256


def relationship_endpoints(kind,goal_id,other_goal_id):
    """UUID canonical ordering for a symmetric relation; dependency is directed."""
    if goal_id==other_goal_id:
        raise ValueError("self relationship")
    if kind=="RELATED":
        return tuple(sorted((goal_id,other_goal_id)))
    if kind=="DEPENDS_ON":
        return goal_id,other_goal_id
    raise ValueError("unsupported Goal relationship kind")


def dependency_graph_valid(edges):
    """Kahn traversal of a bounded directed graph, including existing edges.

    Stale-source edges remain structurally active until explicitly removed.
    RELATED edges never participate in a dependency cycle.
    """
    children=defaultdict(set)
    indegree={}
    count=0
    for goal,other in edges:
        count+=1
        if count>MAX_ACTIVE_RELATIONSHIPS or goal==other:
            return False
        indegree.setdefault(goal,0)
        indegree.setdefault(other,0)
        if other in children[goal]:
            return False
        children[goal].add(other)
        indegree[other]+=1
    ready=deque(node for node,degree in indegree.items() if degree==0)
    visited=0
    while ready:
        node=ready.popleft()
        visited+=1
        for other in children[node]:
            indegree[other]-=1
            if indegree[other]==0:
                ready.append(other)
    return visited==len(indegree)
