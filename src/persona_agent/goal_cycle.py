"""Goal-owned recurring progress projection over authoritative Task evidence.

No new worker, goal status mutation, completion counter, or operation grant.
Planning is a read-only proposal; the Task owner rechecks it inside the
existing separate exact approval command and transaction before creating work.
"""
from collections import Counter
from datetime import date
from zoneinfo import ZoneInfo
from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_state import _read_selected
from .goal_outcome import _locked_lineage,_goal_source_current
from .goal_alignment import delegated_original_issue
from .goal_decomposition import _authorized_lineage
from .operation_contracts import require_idle
from .runtime import VersionConflict
from . import task_state
from .task_state import _confirmation_state,_graph_read_lock
from .goal_cycle_contracts import (
    MAX_CYCLE_TARGET,recurring_count,calendar_count_measure,cycle_bounds,cycle_instants,
    task_draft,RecurringGoalView,RecurringOccurrenceView,
)


def _within_goal_window(goal,left,right):
    return (right>goal["created_at"]
            and (goal["evaluation_start_at"] is None or left>=goal["evaluation_start_at"])
            and (goal["evaluation_end_at"] is None or right<=goal["evaluation_end_at"])
            and (goal["target_at"] is None or right<=goal["target_at"]))


def _origin_current(cur,chain):
    """Original attribution, not current work admission.

    Reuse the actual creation/accepted edge proof and its source pins.
    Pause, closure, later strategy/coverage review and elapsed windows do
    not themselves erase a historically attributed occurrence. This is
    not a substitute for any execution/alignment authorization gate.
    """
    for index,goal in enumerate(chain):
        if goal["creation_authority"]=="USER_APPROVED":
            if not _goal_source_current(cur,goal):
                return False
        elif (index+1>=len(chain)
              or delegated_original_issue(cur,goal,chain[index+1]) is not None):
            return False
    return True


def _occurrences(cur,actor,goal,start,end,left,right,calendar_timezone,*,ignore_task_id=None):
    return _occurrences_for_scope(cur,actor.user_id,goal,start,end,left,right,calendar_timezone,ignore_task_id=ignore_task_id)


def _occurrences_for_scope(cur,user_id,goal,start,end,left,right,calendar_timezone,*,ignore_task_id=None):
    """Read current reports and effective confirmations under Task graph lock."""
    cur.execute(
        """SELECT s.ordinal,s.window_end,s.calendar_timezone,s.window_start_at,s.window_end_at,
                  workflow_task_plan_current(t.user_id,t.instance_id,t.task_id) AS plan_current,
                  t.task_id,t.version AS task_version,t.status AS task_status,
                  t.created_at AS task_created_at,r.report_id,r.report,r.source_turn_id,r.source_current,
                  source.created_at AS source_at, c.confirmation_id,c.report_id AS confirmed_report_id
           FROM goal_recurring_task_slots s
           JOIN goal_tasks t ON t.task_id=s.task_id AND t.goal_id=s.goal_id
             AND t.user_id=s.user_id AND t.instance_id=s.instance_id
           LEFT JOIN LATERAL (
               SELECT r.report_id,r.report,r.source_turn_id,r.source_conversation_id,
                      workflow_task_report_current(r.user_id,r.instance_id,r.report_id) AS source_current
               FROM task_outcome_reports r JOIN events e ON e.event_id=r.event_id
               WHERE r.task_id=t.task_id AND r.goal_id=t.goal_id
                 AND r.user_id=t.user_id AND r.instance_id=t.instance_id
               ORDER BY e.stream_sequence DESC LIMIT 1
           ) r ON true
           LEFT JOIN conversation_turns source ON source.turn_id=r.source_turn_id
             AND source.conversation_id=r.source_conversation_id
             AND source.user_id=t.user_id AND source.instance_id=t.instance_id
           LEFT JOIN LATERAL (
               SELECT c.confirmation_id,c.report_id FROM task_user_confirmations c
               WHERE c.task_id=t.task_id AND c.goal_id=t.goal_id
                 AND c.user_id=t.user_id AND c.instance_id=t.instance_id
               ORDER BY c.task_version DESC LIMIT 1
           ) c ON true
           WHERE s.goal_id=%s AND s.user_id=%s AND s.instance_id=%s
             AND s.window_start=%s
             AND (%s::uuid IS NULL OR s.task_id<>%s::uuid)
           ORDER BY s.ordinal LIMIT %s""",
        (goal["goal_id"],user_id,goal["instance_id"],start,ignore_task_id,
         ignore_task_id,MAX_CYCLE_TARGET+1),
    )
    rows=cur.fetchall()
    if (len(rows)>MAX_CYCLE_TARGET
        or [row["ordinal"] for row in rows]!=list(range(1,len(rows)+1))
        or any(row["window_end"]!=end
               or (row["calendar_timezone"],row["window_start_at"],row["window_end_at"])
                  !=((calendar_timezone,left,right) if calendar_timezone!="UTC" else (None,None,None))
               for row in rows)):
        # A changed calendar mapping is not authority to reinterpret an
        # immutable previously approved occurrence or allocate a duplicate.
        return None
    ids=[row["task_id"] for row in rows]
    unmet,effective,_,current=task_state._confirmation_state_for_scope(cur,user_id,goal["instance_id"],ids)
    eligible={}
    for row in rows:
        status=row["task_status"]
        if status=="NEEDS_REVIEW" or not row["plan_current"]:
            state="REQUIRES_REASSESSMENT"
        elif status not in ("USER_REPORTED_DONE","USER_CONFIRMED"):
            state="NONE"
        elif (row["report"]!="DONE" or row["source_at"] is None or not row["source_current"]
              or unmet.get(row["task_id"])):
            state="REQUIRES_REASSESSMENT"
        elif not (left<=row["source_at"]<right
                  and row["source_at"]>=row["task_created_at"]):
            state="OUTSIDE_WINDOW"
        elif status=="USER_CONFIRMED":
            state=("USER_CONFIRMED" if effective.get(row["task_id"])
                   and current.get(row["task_id"])==row["confirmation_id"]
                   and row["confirmed_report_id"]==row["report_id"]
                   else "REQUIRES_REASSESSMENT")
        else:
            state="USER_REPORTED"
        eligible[row["task_id"]]=state
    # Reusing a single source across slots cannot inflate a count. Exclude
    # all ambiguous claims, rather than choosing an arbitrary occurrence.
    sources=Counter(row["source_turn_id"] for row in rows
        if eligible[row["task_id"]] in ("USER_REPORTED","USER_CONFIRMED"))
    result=[]
    for row in rows:
        state=eligible[row["task_id"]]
        if state in ("USER_REPORTED","USER_CONFIRMED") and sources[row["source_turn_id"]]>1:
            state="DUPLICATE_SOURCE"
        result.append(RecurringOccurrenceView(
            ordinal=row["ordinal"],task_id=row["task_id"],task_version=row["task_version"],
            task_status=row["task_status"],evidence_state=state,
            report_id=row["report_id"],source_turn_id=row["source_turn_id"],
            confirmation_id=row["confirmation_id"],
        ))
    return tuple(result)



def _plan_locked(cur,actor,goal,window_start=None,*,ignore_task_id=None):
    return _plan_for_scope(cur,actor.user_id,goal,window_start,ignore_task_id=ignore_task_id)


def _plan_for_scope(cur,user_id,goal,window_start=None,*,ignore_task_id=None):
    base=dict(goal_id=goal["goal_id"],goal_version=goal["version"],
        goal_status=goal["status"],desired_outcome=goal["desired_outcome"],
        success_criterion=goal["success_criterion"])
    measure=recurring_count(goal["desired_outcome"],goal["success_criterion"])
    if measure is None:
        return RecurringGoalView(**base,decision="UNSUPPORTED")
    _,calendar_timezone=calendar_count_measure(goal["desired_outcome"],goal["success_criterion"])
    now=task_state._task_clock(cur)
    today=now.astimezone(ZoneInfo(calendar_timezone)).date() if calendar_timezone!="UTC" else now.date()
    start,end=cycle_bounds(measure[2],window_start or today)
    if window_start is not None and start!=window_start:
        raise ValueError("window_start must be the canonical "+calendar_timezone+" cycle start")
    left,right=cycle_instants(start,end,calendar_timezone)
    base.update(period=measure[2],unit=measure[1],target=measure[3],
                window_start=start,window_end=end,calendar_timezone=calendar_timezone,
                window_start_at=left,window_end_at=right)
    if calendar_timezone!="UTC":
        # Explicit user-approved root criteria only in this first local
        # slice. Do not silently inherit or translate another Goal's calendar.
        if goal["parent_goal_id"] is not None:
            return RecurringGoalView(**base,decision="UNSUPPORTED")
    # Delegation does not copy dates onto children. Their effective
    # evaluation window is the intersection of every approved ancestor's
    # constraints and their own. Read the authoritative chain rather than
    # denormalizing dates or relying on ACTIVE status alone. Both callers
    # validate lineage; task admission also locks the full ancestry.
    cur.execute(
        """WITH RECURSIVE chain AS (
               SELECT g.*,0 AS distance FROM goal_records g
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s
               UNION ALL
               SELECT g.*,c.distance+1 FROM goal_records g
               JOIN chain c ON g.goal_id=c.parent_goal_id
               WHERE g.user_id=%s AND g.instance_id=%s AND c.distance<5
           ) SELECT * FROM chain ORDER BY distance""",
        (goal["goal_id"],user_id,goal["instance_id"],user_id,goal["instance_id"]),
    )
    chain=cur.fetchall()
    if (not chain or chain[-1]["parent_goal_id"] is not None
        or len({row["goal_id"] for row in chain})!=len(chain)
        or any(row["depth"]!=len(chain)-i-1 for i,row in enumerate(chain))):
        raise VersionConflict("invalid recurring Goal ancestry")
    if any(not _within_goal_window(row,left,right) for row in chain):
        return RecurringGoalView(**base,decision="OUTSIDE_APPROVED_WINDOW")
    rows=_occurrences_for_scope(cur,user_id,goal,start,end,left,right,calendar_timezone,
                      ignore_task_id=ignore_task_id)
    if rows is None or len(rows)>measure[3]:
        return RecurringGoalView(**base,decision="CALENDAR_REASSESSMENT_REQUIRED")
    if not _origin_current(cur,chain):
        # Keep raw occurrence IDs/statuses visible for audit and correction,
        # but no eligible credit or new work follows from withdrawn origin.
        return RecurringGoalView(**base,decision="GOAL_ORIGIN_REASSESSMENT",
            occurrences=tuple(row.model_copy(update={"evidence_state":"REQUIRES_REASSESSMENT"})
                              for row in rows))
    confirmed=sum(r.evidence_state=="USER_CONFIRMED" for r in rows)
    reported=sum(r.evidence_state in ("USER_REPORTED","USER_CONFIRMED") for r in rows)
    base.update(occurrences=rows,reported_count=reported,confirmed_count=confirmed)
    # This is a current evidence projection, not a historical as-of read.
    # Corrections can invalidate earlier cycle counts. No roll-up by child.
    if confirmed>=measure[3]:
        return RecurringGoalView(**base,decision="USER_CONFIRMED_TARGET_REPORTED_MET")
    if not left<=now<right:
        return RecurringGoalView(**base,decision="WINDOW_CLOSED")
    if any(row["status"]!="ACTIVE" for row in chain):
        return RecurringGoalView(**base,decision="INACTIVE")
    cur.execute(
        """SELECT EXISTS(SELECT 1 FROM goal_records
             WHERE parent_goal_id=%s AND user_id=%s AND instance_id=%s
               AND status<>'ABANDONED')
           OR EXISTS(SELECT 1 FROM goal_subgoal_proposals
             WHERE parent_goal_id=%s AND user_id=%s AND instance_id=%s
               AND status='PENDING_REVIEW') AS competing""",
        (goal["goal_id"],user_id,goal["instance_id"],
         goal["goal_id"],user_id,goal["instance_id"]),
    )
    if cur.fetchone()["competing"]:
        return RecurringGoalView(**base,decision="CHILDREN_OR_REVIEW")
    cur.execute(
        """SELECT EXISTS (
               SELECT 1 FROM goal_tasks t
               WHERE t.goal_id=%s AND t.user_id=%s AND t.instance_id=%s
                 AND t.status<>'CANCELLED'
                 AND NOT EXISTS (
                     SELECT 1 FROM goal_recurring_task_slots s
                     WHERE s.task_id=t.task_id AND s.goal_id=t.goal_id
                       AND s.user_id=t.user_id AND s.instance_id=t.instance_id
                 )
           ) AS unmapped""",
        (goal["goal_id"],user_id,goal["instance_id"]),
    )
    if cur.fetchone()["unmapped"]:
        return RecurringGoalView(**base,decision="UNMAPPED_TASKS")
    # Existing task work, uncertain evidence or cancelled occurrence stops
    # expansion. Do not create a replacement that bypasses user priorities.
    if any(r.evidence_state!="USER_CONFIRMED" for r in rows):
        return RecurringGoalView(**base,decision="WAIT_FOR_EVIDENCE")
    cur.execute(
        """SELECT 1 FROM goal_tasks WHERE user_id=%s AND instance_id=%s
             AND exclusive_only LIMIT 1""",(user_id,goal["instance_id"]),
    )
    if cur.fetchone() is not None:
        return RecurringGoalView(**base,decision="EXCLUSIVE_OTHER")
    ordinal=len(rows)+1
    # Closed windows retain evidence but cannot consume current-cycle
    # capacity. Target (<=12), immutable slot uniqueness and the
    # one-unresolved-occurrence rule bound active work.
    if ordinal>measure[3]:
        return RecurringGoalView(**base,decision="BUDGET_EXHAUSTED")
    return RecurringGoalView(**base,decision="PROPOSE_ONE_TASK",
        next_task=task_draft(goal["goal_id"],goal["version"],measure,start,end,ordinal,
                             calendar_timezone=calendar_timezone))



def read_recurring_goal(connection,actor,instance_id,goal_id,*,window_start:date|None=None):
    """Read one scoped goal/cycle; never persist a task or count."""
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _read_selected(cur,actor,instance_id)
            _graph_read_lock(cur,actor,instance_id)
            # Same sorted ancestry lock order as Task admission. No new
            # Goal locks after the Memory fence.
            goal=_locked_lineage(cur,actor,instance_id,goal_id,write=False)[0]
            _authorized_lineage(cur,actor,instance_id,goal)
            from .workflow_evidence import lock_scope
            lock_scope(cur,actor.user_id,instance_id)
            return _plan_locked(cur,actor,goal,window_start)


def validate_recurring_task(cur,actor,goal,command,*,ignore_task_id=None):
    """Task owner calls under graph/ancestry locks, after exact user approval."""
    _authorized_lineage(cur,actor,command.instance_id,goal)
    plan=_plan_locked(cur,actor,goal,command.window_start,ignore_task_id=ignore_task_id)
    if plan.decision!="PROPOSE_ONE_TASK" or plan.next_task is None:
        raise VersionConflict("recurring decomposition stopped: "+plan.decision)
    fields=set(type(plan.next_task).model_fields)
    if command.model_dump(include=fields)!=plan.next_task.model_dump():
        raise VersionConflict("recurring task does not match the current owner-derived proposal")
    return plan
