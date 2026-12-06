"""P0 contested-slot ordering for registered one-unit AGENT operations.

Priority is an ordering policy, not admission authority. Probe the ordinary
candidate with the existing gates and resource reservation first; roll back
before trying any preferred peer. The promoted peer must pass all ordinary
gates AND prove a current preference at its own final resource boundary.
No lock is retained from the displaced candidate, no preemption, no global
priority-class change. A failed promotion falls back to FIFO.
"""
from .contracts import TrustedActor
from .goal_arbitration import _blocks_pair_preference,_open_rows,_ordering_rows,_project_rows
from .goal_outcome import _read_lineage
from .goal_relationships import _graph_lock
from .procedure_agent_gate import require_agent_evidence_current
from .tool_contracts import PROCEDURE_AGENT_OPERATION,RESOURCE_KEY,SLOW_TOOL
from .workflow_evidence import lock_scope,source_current

MAX_PROMOTION_PEERS=32


def contested_slot(operation,pools):
    """Two one-unit peers cannot both use the remaining physical/quota space."""
    if (operation["operation_type"]!=PROCEDURE_AGENT_OPERATION
        or operation["priority_class"] not in ("P1","P2") or len(pools)!=1):
        return False
    pool,units=pools[0]
    return (pool["resource_key"]==RESOURCE_KEY and units==1
        and min(pool["capacity_units"]-pool["active_units"],
                pool["capacity_units"]-pool["p0_reserved_units"]
                    -pool["active_non_p0_units"])==1)


def prepare_claim_priority(cur,actor,instance_id,task):
    """Before ANY Goal row lock: extend the existing sorted Goal lock union.

    Caller already owns Task graph and candidate Task/Run/Step locks.
    Arbitration writes use the same relationship graph fence. Only the
    candidate's incident pair records are relevant; no broad owner mutation.
    """
    _graph_lock(cur,actor,instance_id,read=True)
    root=_read_lineage(cur,actor,instance_id,task["goal_id"])[-1]["goal_id"]
    rows=[row for row in _open_rows(cur,actor.user_id,instance_id)
          if root in (row["goal_id"],row["other_goal_id"])]
    # Task-only ordering can encounter a resolved root conflict even with
    # no open Goal preference. Bound peer discovery before Goal row locks.
    cur.execute(
        """SELECT DISTINCT goal_id FROM goal_tasks
           WHERE user_id=%s AND instance_id=%s
             AND (preferred_over_task_id=%s OR task_id=%s)
             AND status='PLANNED' AND NOT suspended
           ORDER BY goal_id LIMIT %s""",
        (actor.user_id,instance_id,task["task_id"],
         task["preferred_over_task_id"],MAX_PROMOTION_PEERS))
    peer_goal_ids=[row["goal_id"] for row in cur.fetchall()]
    if not rows and not peer_goal_ids:
        return None
    peer_roots={_read_lineage(cur,actor,instance_id,gid)[-1]["goal_id"]
                for gid in peer_goal_ids}
    rows=_ordering_rows(cur,actor.user_id,instance_id,rows,
                        pairs=[(root,peer) for peer in peer_roots])
    extra_roots={gid for row in rows for gid in (row["goal_id"],row["other_goal_id"])}
    return dict(root=root,rows=rows,task=task,
        covered_roots=extra_roots|peer_roots|{root},
        extra_roots=tuple(sorted(extra_roots)))


def _live_views(cur,operation,stage):
    context=stage.get("_claim_priority")
    if context is None:
        return None,()
    uid,iid=operation["user_id"],operation["instance_id"]
    actor=TrustedActor(user_id=uid,source_id="operation.priority")
    # Resource/group locks and ordinary reservations already exist. No
    # additional domain locks here. P1 with no dependencies also gets the
    # same late Memory fence when an ordering preference is considered.
    lock_scope(cur,uid,iid)
    require_agent_evidence_current(cur,stage)
    return context,_project_rows(cur,actor,iid,context["rows"],locked_goals=context["goals"])


def _task_rule(cur,preferred,other):
    """Exact latest explicit Task preference, not the denormalized bit alone."""
    if preferred["preferred_over_task_id"]!=other["task_id"]:
        return None
    if other["preferred_over_task_id"]==preferred["task_id"]:
        return None  # reciprocal Task preferences require review, not a tie flip
    cur.execute(
        """SELECT p.*,e.event_type,e.trust_level,e.payload
           FROM task_priority_rules p JOIN events e ON e.event_id=p.event_id
             AND e.user_id=p.user_id AND e.instance_id=p.instance_id
           WHERE p.user_id=%s AND p.instance_id=%s AND p.task_id=%s
             AND p.rule IN ('PREFER_OVER','CLEAR_PREFERENCE')
           ORDER BY p.task_version DESC,p.priority_id LIMIT 1""",
        (preferred["user_id"],preferred["instance_id"],preferred["task_id"]))
    row=cur.fetchone()
    if (row is None or row["rule"]!="PREFER_OVER" or row["other_task_id"]!=other["task_id"]
        or row["task_version"]>preferred["task_version"]
        or row["event_type"]!="goal.task.priority.set.v1"
        or row["trust_level"]!="AUTHENTICATED_USER" or not isinstance(row["payload"],dict)):
        return None
    expected=dict(task_id=str(preferred["task_id"]),rule="PREFER_OVER",
                  other_task_id=str(other["task_id"]),approval_turn_id=str(row["approval_turn_id"]))
    if not all(row["payload"].get(key)==value for key,value in expected.items()):
        return None
    if not source_current(cur,row["user_id"],row["instance_id"],row["source_conversation_id"],
                          row["source_turn_id"],row["approval_turn_id"]):
        return None
    return str(row["event_id"])


def _rule(cur,preferred,other,views,covered_roots):
    # Explicit Task deadlines/exclusivity are not overridden by a preference.
    if (preferred["deadline"] is not None or other["deadline"] is not None
        or preferred["exclusive_only"] or other["exclusive_only"]):
        return None
    pair={preferred["root_id"],other["root_id"]}
    if not pair.issubset(covered_roots):
        return None  # bounded peer proof incomplete; ordinary FIFO remains
    if any(_blocks_pair_preference(v) and {v.goal_id,v.other_goal_id}==pair for v in views):
        return None
    event=_task_rule(cur,preferred,other)
    if event:
        return dict(kind="TASK_PREFER_OVER",event_id=event)
    # An explicit Task ordering slot takes precedence over a Goal tie-break.
    if preferred["preferred_over_task_id"] is not None or other["preferred_over_task_id"] is not None:
        return None
    for v in views:
        if (v.state=="PREFERENCE_CURRENT" and v.preferred_goal_id==preferred["root_id"]
            and {v.goal_id,v.other_goal_id}==pair):
            return dict(kind="GOAL_RESOURCE_PREFERENCE",event_id=str(v.event_id),
                        arbitration_id=str(v.arbitration_id),revision=v.revision)
    return None


def _queued_peers(cur,operation,*,roots=(),target_task=None,only_id=None):
    """Bounded, scoped hints. The promoted peer still passes FULL P0 gates.

    No locks on a second Operation or Run/Task. This is not a grant or an
    alternative scheduler. Descendant traversal follows bounded Goal depth.
    The original candidate has already passed the ordinary admission path.
    """
    cur.execute(
        """WITH RECURSIVE descendants AS (
               SELECT goal_id,goal_id AS root_id,depth FROM goal_records
               WHERE user_id=%s AND instance_id=%s AND goal_id=ANY(%s::uuid[])
                 AND parent_goal_id IS NULL AND status='ACTIVE'
               UNION ALL
               SELECT g.goal_id,d.root_id,g.depth FROM descendants d
               JOIN goal_records g ON g.parent_goal_id=d.goal_id AND g.depth=d.depth+1
               WHERE g.user_id=%s AND g.instance_id=%s AND g.status='ACTIVE' AND g.depth<=5
           )
           SELECT o.operation_id,o.version AS operation_version,o.user_id,o.instance_id,
                  t.task_id,t.version AS task_version,t.goal_id,t.preferred_over_task_id,
                  t.deadline,t.exclusive_only,d.root_id
           FROM operations o
           JOIN procedure_agent_operation_authorizations a
             ON a.operation_id=o.operation_id AND a.user_id=o.user_id AND a.instance_id=o.instance_id
           JOIN goal_tasks t ON t.task_id=o.task_id AND t.user_id=o.user_id AND t.instance_id=o.instance_id
           JOIN procedure_runs run ON run.run_id=a.run_id AND run.user_id=o.user_id
             AND run.instance_id=o.instance_id
           JOIN procedure_run_steps step ON step.run_id=run.run_id AND step.step_id=a.step_id
             AND step.user_id=o.user_id AND step.instance_id=o.instance_id
           LEFT JOIN descendants d ON d.goal_id=t.goal_id
           WHERE o.user_id=%s AND o.instance_id=%s AND o.priority_class=%s
             AND o.operation_type=%s AND o.execution_policy=%s
             AND o.selection_generation=%s AND o.background_epoch IS NOT DISTINCT FROM %s::bigint
             AND o.operation_id<>%s AND o.status IN ('QUEUED','RETRY_WAIT')
             AND o.eligible_at<=clock_timestamp() AND o.attempt_count<o.max_attempts
             AND (o.deadline IS NULL OR o.deadline>clock_timestamp())
             AND a.state='AUTHORIZED' AND a.task_id=t.task_id AND a.task_version=t.version
             AND a.run_version=run.version AND run.status='ACTIVE'
             AND a.step_version=step.version AND step.status IN ('NOT_STARTED','FAILED','BLOCKED')
             AND step.executor='AGENT' AND step.capability=%s
             AND t.status='PLANNED' AND NOT t.suspended AND t.executor='AGENT' AND t.capability=%s
             AND t.deadline IS NULL AND NOT t.exclusive_only
             AND (o.operation_id=%s OR (%s::uuid IS NULL AND
                   (d.goal_id IS NOT NULL OR t.preferred_over_task_id=%s)))
             AND EXISTS (SELECT 1 FROM operation_resource_requests req
                         WHERE req.operation_id=o.operation_id AND req.resource_key=%s AND req.units=1)
             AND NOT EXISTS (SELECT 1 FROM operation_resource_requests req
                             WHERE req.operation_id=o.operation_id AND req.resource_key<>%s)
             AND NOT EXISTS (SELECT 1 FROM operation_dependencies dep JOIN operations parent
                             ON parent.operation_id=dep.depends_on_id
                             WHERE dep.operation_id=o.operation_id AND parent.status<>'COMPLETED')
             AND NOT EXISTS (SELECT 1 FROM operation_concurrency_locks l
                             WHERE l.user_id=o.user_id AND l.instance_id=o.instance_id
                               AND l.group_key=o.concurrency_group)
             AND workflow_task_plan_current(o.user_id,o.instance_id,t.task_id)
             AND workflow_run_current(o.user_id,o.instance_id,run.run_id)
             AND workflow_agent_grant_current(o.user_id,o.instance_id,o.operation_id)
           ORDER BY o.eligible_at,o.created_at,o.operation_id LIMIT %s""",
        (operation["user_id"],operation["instance_id"],list(roots),
         operation["user_id"],operation["instance_id"],operation["user_id"],operation["instance_id"],
         operation["priority_class"],PROCEDURE_AGENT_OPERATION,operation["execution_policy"],
         operation["selection_generation"],operation["background_epoch"],operation["operation_id"],
         SLOW_TOOL,SLOW_TOOL,only_id,only_id,target_task,RESOURCE_KEY,RESOURCE_KEY,MAX_PROMOTION_PEERS))
    rows=cur.fetchall()
    actor=TrustedActor(user_id=operation["user_id"],source_id="operation.priority")
    for row in rows:
        if row["root_id"] is None:
            # Task-only preference can cross independent roots. Read immutable
            # ancestry identity without acquiring a new Goal lock here.
            row["root_id"]=_read_lineage(cur,actor,operation["instance_id"],row["goal_id"])[-1]["goal_id"]
    return rows


def _candidate(context):
    task=context["task"]
    return {**task,"task_version":task["version"],"root_id":context["root"]}


def preferred_peers(cur,operation,stage):
    context,views=_live_views(cur,operation,stage)
    if context is None:
        return ()
    other=_candidate(context)
    if other["deadline"] is not None or other["exclusive_only"]:
        return ()
    roots=[v.preferred_goal_id for v in views
           if v.state=="PREFERENCE_CURRENT" and v.preferred_goal_id!=context["root"]]
    peers=_queued_peers(cur,operation,roots=roots,target_task=other["task_id"])
    # Direct Task preference outranks Goal tie-break, within each FIFO set.
    task_peers,goal_peers=[],[]
    for peer in peers:
        rule=_rule(cur,peer,other,views,context["covered_roots"])
        if rule is not None:
            (task_peers if rule["kind"]=="TASK_PREFER_OVER" else goal_peers).append(peer["operation_id"])
    return tuple(task_peers+goal_peers)


def revalidate_promotion(cur,operation,stage,displaced):
    """Current revision proof at the promoted candidate's own resource fence."""
    context,views=_live_views(cur,operation,stage)
    if context is None:
        return None
    rows=_queued_peers(cur,operation,only_id=displaced["operation_id"])
    if len(rows)!=1 or rows[0]["operation_version"]!=displaced["version"]:
        return None
    rule=_rule(cur,_candidate(context),rows[0],views,context["covered_roots"])
    if rule is None:
        return None
    return {**rule,"displaced_operation_id":str(displaced["operation_id"]),
            "resource_key":RESOURCE_KEY}
