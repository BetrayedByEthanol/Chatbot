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

def reachable_dependency_edges(root,edges):
    """Return each reachable directed edge once, with bounded traversal.

    Check the full active graph first, not just the requested component.
    Reject malformed or cyclic state rather than treating it as readiness.
    """
    edges=tuple(edges)
    if not dependency_graph_valid(edges):
        raise ValueError("invalid Goal dependency graph")
    outgoing=defaultdict(list)
    for left,right in edges:
        outgoing[left].append(right)
    seen=set()
    reached=set()
    queue=deque([root])
    while queue:
        node=queue.popleft()
        if node in seen:
            continue
        seen.add(node)
        for other in outgoing[node]:
            reached.add((node,other))
            queue.append(other)
    return tuple(sorted(reached))


def dependency_readiness_state(*,origin_current,relationship_states,prerequisite_states):
    """Conservative aggregate. Invalid evidence outranks mere unfinished work."""
    if not origin_current:
        return "REASSESSMENT_REQUIRED","GOAL_ORIGIN_UNVERIFIED"
    if any(s!="CURRENT" for s in relationship_states):
        return "REASSESSMENT_REQUIRED","RELATIONSHIP_REASSESSMENT"
    if any(s=="REASSESSMENT_REQUIRED" for s in prerequisite_states):
        return "REASSESSMENT_REQUIRED","PREREQUISITE_REASSESSMENT"
    if any(s=="WAITING" for s in prerequisite_states):
        return "WAITING","PREREQUISITE_UNFINISHED"
    if not relationship_states:
        return "NO_PREREQUISITES","NO_PREREQUISITES"
    return "SATISFIED","ALL_PREREQUISITES_SATISFIED"
