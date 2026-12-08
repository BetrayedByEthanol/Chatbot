"""F11.2 Goal-owned planning evidence over existing owner identities.

The Goal journal retains exact user-approved planning facts. Task/Strategy
owners still own definitions, selection and readiness; this module does
not mutate them. Graph fence serializes planning fact revisions and reads.
No scheduling, ranking, inferred approval or execution policy here.
"""
from datetime import timezone
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_contracts import PlanningInputResult, SetPlanningInputCommand
from .goal_state import _command, _goal, _publish, _read_selected, _version
from .operation_contracts import require_idle
from .planning_input_contracts import PlanningInput, PlanningInputView
from .runtime import PermissionDenied, VersionConflict
from .task_state import _graph_lock, _graph_read_lock, _task
from .workflow_evidence import lock_scope, require_command_source, source_current

_EVENT = "goal.planning.input.recorded.v1"
_ADAPTER = TypeAdapter(PlanningInput)


def _subject(instance_id, value):
    if value.kind == "PURSUIT":
        return value.goal_id
    if value.kind == "TASK_EFFORT":
        return value.task_id
    if value.kind == "STRATEGY_EFFORT":
        return value.selection_id
    return instance_id


def _head(cur, user_id, instance_id, kind, subject_id):
    cur.execute(
        """SELECT event_id, payload, trust_level, schema_version
           FROM events WHERE user_id=%s AND instance_id=%s
             AND event_type='goal.planning.input.recorded.v1'
             AND payload->>'kind'=%s AND payload->>'subject_id'=%s
           ORDER BY stream_sequence DESC LIMIT 1""",
        (user_id, instance_id, kind, str(subject_id)),
    )
    return cur.fetchone()


def _decode(row, instance_id, kind, subject_id):
    p = row["payload"]
    try:
        if (row["trust_level"] != "AUTHENTICATED_USER" or row["schema_version"] != 1
                or p["kind"] != kind or UUID(p["subject_id"]) != subject_id
                or type(p["revision"]) is not int or p["revision"] < 1
                or p["dispatch_authorized"] is not False):
            raise ValueError("invalid planning input event")
        value = _ADAPTER.validate_python(p["value"])
        if value.kind != kind or _subject(instance_id, value) != subject_id:
            raise ValueError("planning input identity mismatch")
        conversation_id = UUID(p["source_conversation_id"])
        source_id = UUID(p["source_turn_id"])
        approval_id = UUID(p["approval_turn_id"])
        if source_id == approval_id:
            raise ValueError("planning input lacks separate approval")
    except (KeyError, ValueError, TypeError, AttributeError, ValidationError) as exc:
        raise VersionConflict("planning input history requires reassessment") from exc
    return p["revision"], value, conversation_id, source_id, approval_id


def _now(cur):
    cur.execute("SELECT clock_timestamp() AS now")
    return cur.fetchone()["now"]


def _window(value):
    if value.kind == "AVAILABILITY" and value.budget is not None:
        return value.budget.window
    if value.kind == "STRATEGY_EFFORT" and value.estimate is not None:
        return value.estimate.window
    return None


def _state(value, now):
    if value.kind == "PURSUIT":
        if value.commitment == "UNKNOWN":
            return "UNKNOWN"
        if value.expires_at is not None and value.expires_at <= now:
            return "EXPIRED"
    elif value.kind == "AVAILABILITY":
        if value.budget is None:
            return "UNKNOWN"
    elif value.estimate is None:
        return "UNKNOWN"
    window = _window(value)
    if window is not None:
        if window.end_at.astimezone(timezone.utc) <= now:
            return "EXPIRED"
        if window.start_at.astimezone(timezone.utc) > now:
            return "FUTURE_WINDOW"
    return "CURRENT"


def _project_row(cur, actor, instance_id, kind, subject_id, row, now):
    if row is None:
        return PlanningInputView(kind=kind, subject_id=subject_id,
                                 revision=0, state="UNRECORDED")
    revision, value, conversation_id, source_id, approval_id = _decode(
        row, instance_id, kind, subject_id)
    state = (_state(value, now) if source_current(cur, actor.user_id, instance_id,
             conversation_id, source_id, approval_id) else "REASSESSMENT_REQUIRED")
    return PlanningInputView(kind=kind, subject_id=subject_id, revision=revision,
        event_id=row["event_id"], state=state,
        value=value if state in ("CURRENT", "FUTURE_WINDOW") else None)


def project_planning_input(cur, actor, instance_id, kind, subject_id, *, now):
    """Caller owns Task graph read fence and late Memory fence."""
    return _project_row(cur, actor, instance_id, kind, subject_id,
                        _head(cur, actor.user_id, instance_id, kind, subject_id), now)


def project_planning_inputs(cur, actor, instance_id, subjects, *, now=None):
    """Bounded batch of recorded heads for semantic context, in stable order.

    Missing subjects are unknown, not zero. No historical fallback, no
    unbounded inventory, and no new locks under the caller's Memory fence.
    """
    subjects = sorted(set(subjects))
    if not subjects:
        return ()
    if len(subjects) > 100:
        raise VersionConflict("planning input context exceeds subject budget")
    now = _now(cur) if now is None else now
    cur.execute(
        """SELECT wanted.kind, wanted.subject_id, head.*
           FROM unnest(%s::text[], %s::uuid[]) AS wanted(kind, subject_id)
           CROSS JOIN LATERAL (
               SELECT event_id, payload, trust_level, schema_version
               FROM events
               WHERE user_id=%s AND instance_id=%s
                 AND event_type='goal.planning.input.recorded.v1'
                 AND payload->>'kind'=wanted.kind
                 AND payload->>'subject_id'=wanted.subject_id::text
               ORDER BY stream_sequence DESC LIMIT 1
           ) head ORDER BY wanted.kind, wanted.subject_id""",
        ([kind for kind, _ in subjects], [subject for _, subject in subjects],
         actor.user_id, instance_id))
    rows = cur.fetchall()
    return tuple(_project_row(cur, actor, instance_id, row["kind"], row["subject_id"],
                              row, now) for row in rows)


def read_planning_input(connection, actor, instance_id, kind, subject_id):
    """Scoped read of a planning fact; not a certificate of task readiness."""
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur, actor, instance_id)
        _graph_read_lock(cur, actor, instance_id)
        lock_scope(cur, actor.user_id, instance_id)
        return project_planning_input(cur, actor, instance_id, kind, subject_id,
                                      now=_now(cur))


def record_planning_input(connection, actor, command: SetPlanningInputCommand):
    """Record an exact, separately approved fact with optimistic revision."""
    if type(command) is not SetPlanningInputCommand:
        raise TypeError("expected validated planning input command")

    def apply(cur, who, cmd, receipt):
        uid, iid = who.user_id, cmd.instance_id
        value = cmd.planning_input
        subject = _subject(iid, value)
        _graph_lock(cur, who, iid)
        goal = task = selection = None
        if value.kind in ("PURSUIT", "STRATEGY_EFFORT"):
            goal = _goal(cur, who, iid, value.goal_id, lock="SHARE")
            _version(goal, value.expected_goal_version)
            if goal["status"] not in ("ACTIVE", "PAUSED"):
                raise VersionConflict("planning input requires an ongoing Goal")
            if value.kind == "STRATEGY_EFFORT":
                cur.execute(
                    """SELECT * FROM goal_strategy_selections
                       WHERE goal_id=%s AND user_id=%s AND instance_id=%s
                       ORDER BY goal_version DESC LIMIT 1""",
                    (value.goal_id, uid, iid))
                selection = cur.fetchone()
                if selection is None or selection["selection_id"] != value.selection_id:
                    raise VersionConflict("strategy selection changed")
        elif value.kind == "TASK_EFFORT":
            task = _task(cur, who, iid, value.task_id, lock="SHARE")
            if task["version"] != value.expected_task_version:
                raise VersionConflict("task version changed")
            if task["status"] not in ("PLANNED", "NEEDS_REVIEW"):
                raise VersionConflict("effort estimate requires unfinished Task")
        prior = _head(cur, uid, iid, value.kind, subject)
        revision = _decode(prior, iid, value.kind, subject)[0] if prior else 0
        if revision != cmd.expected_revision:
            raise VersionConflict("planning input revision changed")
        if _state(value, _now(cur)) == "EXPIRED":
            raise VersionConflict("planning input window already expired")
        cur.execute(
            """SELECT count(*) AS n FROM conversation_turns
               WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
                 AND turn_id=ANY(%s) AND selection_generation=%s""",
            (uid, iid, cmd.conversation_id, [cmd.evidence_turn_id, cmd.approval_turn_id],
             cmd.expected_generation))
        if cur.fetchone()["n"] != 2:
            raise PermissionDenied("planning input approval generation changed")
        event = _publish(cur, who, iid, _EVENT, dict(
            kind=value.kind, subject_id=str(subject), revision=revision+1,
            value=value.model_dump(mode="json"),
            previous_event_id=str(prior["event_id"]) if prior else None,
            source_conversation_id=str(cmd.conversation_id),
            source_turn_id=str(cmd.evidence_turn_id),
            approval_turn_id=str(cmd.approval_turn_id),
            dispatch_authorized=False), receipt)
        # Reuse the late Memory fence after the existing event/outbox locks.
        lock_scope(cur, uid, iid)
        require_command_source(cur, who, cmd)
        if goal is not None:
            from .goal_outcome import _goal_source_current
            if not _goal_source_current(cur, goal):
                raise VersionConflict("planning Goal source requires reassessment")
        if selection is not None:
            from .strategy_effectiveness import _selection_current
            if not _selection_current(cur, goal, selection):
                raise VersionConflict("planning strategy source requires reassessment")
        if task is not None:
            cur.execute("SELECT workflow_task_plan_current(%s,%s,%s) AS eligible",
                        (uid, iid, task["task_id"]))
            if not cur.fetchone()["eligible"]:
                raise VersionConflict("planning Task source requires reassessment")
        if _state(value, _now(cur)) == "EXPIRED":
            raise VersionConflict("planning input expired during admission")
        return PlanningInputResult(kind=value.kind, subject_id=subject,
                                   revision=revision+1, event_id=event)

    return _command(connection, actor, command, "goal.planning.input.set.v1",
                    apply, result_model=PlanningInputResult)
