"""Read-only ALIGN-01 validators working through existing domain-owned records.

These checks do NOT modify goal, task or procedure state. A domain-specific
approval is still required for corrections, new strategy selections or method
changes; P4-04 owns actual autonomous step admission.
"""
from datetime import datetime, timezone
from uuid import UUID

from .contracts import TrustedActor
from .task_state import _confirmation_state, _graph_read_lock
from .runtime import VersionConflict
from .workflow_evidence import current as evidence_current,lock_scope
from .goal_dependency_readiness import lock_dependency_reads,dependency_alignment_snapshot
from .goal_alignment import goal_alignment


def _outcome(decision,reason,task,goal_versions=None,run=None,priority=1):
    return dict(
        decision=decision,reason=reason,task_version=task["version"],
        goal_id=task["goal_id"],goal_versions=goal_versions or {},
        procedure_run_id=run["run_id"] if run else None,
        procedure_run_version=run["version"] if run else None,
        priority_rank=priority,
    )


def validate_task_alignment(cur,user_id:UUID,instance_id:UUID,task:dict,*,dependency)->dict:
    """A task-specific, deterministic owner's projection; no LLM or tools.

    Version pins and explicit approved run/strategy bindings are checked.
    Semantic parent contributions with no persisted approval are REVIEW,
    not inferred from attractive prose. Unrelated tasks remain independently
    eligible to pass the later P4-04 authority gate.
    """
    priority=0 if task["exclusive_only"] else 1
    decision,reason,versions=goal_alignment(cur,user_id,instance_id,task["goal_id"])
    # Preserve the independent Task gate ordering for an otherwise valid
    # but unreviewed contribution; a missing/withdrawn origin fails closed.
    if decision!="ELIGIBLE" and reason!="GOAL_LINEAGE_UNVERIFIED":
        return _outcome(decision,reason,task,versions,priority=priority)
    if task["executor"]!="AGENT":
        return _outcome("BLOCKED","NOT_AGENT_WORK",task,versions,priority=priority)
    # An agent Task must originate in a real authenticated Task-owned event.
    # Cognitive proposals, even source-linked ones, are not action approval.
    cur.execute(
        """SELECT trust_level,payload->>'task_id' AS claimed_task
           FROM events WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
        (task["event_id"],user_id,instance_id),
    )
    created=cur.fetchone()
    if (created is None or created["trust_level"]!="AUTHENTICATED_USER"
        or created["claimed_task"]!=str(task["task_id"])):
        return _outcome("BLOCKED","SOURCE_UNVERIFIED",task,versions,priority=priority)
    if not evidence_current(cur,user_id,instance_id,"task_plan",task["task_id"]):
        return _outcome("REVIEW","SOURCE_UNVERIFIED",task,versions,priority=priority)
    if task["status"]!="PLANNED":
        return _outcome("BLOCKED","TASK_INACTIVE",task,versions,priority=priority)
    if task["suspended"]:
        return _outcome("BLOCKED","PRIORITY_SUSPENDED",task,versions,priority=priority)
    if task["deadline"] is not None and task["deadline"]<=datetime.now(timezone.utc):
        return _outcome("BLOCKED","DEADLINE_EXPIRED",task,versions,priority=priority)
    cur.execute(
        """SELECT 1 FROM goal_tasks
           WHERE user_id=%s AND instance_id=%s AND exclusive_only
             AND task_id<>%s LIMIT 1""",
        (user_id,instance_id,task["task_id"]),
    )
    if cur.fetchone():
        return _outcome("BLOCKED","EXCLUSIVE_OTHER",task,versions,priority=priority)
    unmet,_,_,_=_confirmation_state(
        cur,TrustedActor(user_id=user_id,source_id="background.alignment"),
        instance_id,[task["task_id"]],
    )
    if unmet.get(task["task_id"]):
        return _outcome("BLOCKED","PREREQUISITE_UNMET",task,versions,priority=priority)
    if dependency is not None:
        # Distinguish unfinished work from withdrawn/invalid Goal evidence.
        # The owner projection includes all reachable roots, not just direct
        # links. Do not treat this as approval of an unresolved contribution.
        waiting=dependency.state=="WAITING"
        return _outcome("BLOCKED" if waiting else "REVIEW",
                        "GOAL_PREREQUISITE_UNFINISHED" if waiting
                        else "GOAL_DEPENDENCY_REASSESSMENT",
                        task,versions,priority=priority)
    if decision!="ELIGIBLE":
        return _outcome(decision,reason,task,versions,priority=priority)

    cur.execute(
        """SELECT * FROM procedure_runs
           WHERE user_id=%s AND instance_id=%s AND task_id=%s
           ORDER BY created_at DESC,run_id DESC LIMIT 1""",
        (user_id,instance_id,task["task_id"]),
    )
    run=cur.fetchone()
    if run is None:
        return _outcome("REVIEW","MISSING_APPROVED_RUN",task,versions,priority=priority)
    if run["status"]!="ACTIVE":
        return _outcome("BLOCKED","RUN_INACTIVE",task,versions,run,priority)
    if not evidence_current(cur,user_id,instance_id,"run",run["run_id"]):
        return _outcome("REVIEW","SOURCE_UNVERIFIED",task,versions,run,priority)
    cur.execute(
        """SELECT i.persona_id FROM persona_instances i
           WHERE i.user_id=%s AND i.id=%s""",(user_id,instance_id),
    )
    persona=cur.fetchone()
    cur.execute(
        """SELECT 1 FROM procedure_template_versions tv
           JOIN procedure_templates t ON t.template_id=tv.template_id
             AND t.persona_id=tv.persona_id
           WHERE tv.template_id=%s AND tv.version=%s
             AND tv.persona_id=%s AND t.approved""",
        (run["template_id"],run["template_version"],
         persona["persona_id"] if persona else None),
    )
    if (persona is None or run["persona_id"]!=persona["persona_id"]
        or cur.fetchone() is None):
        return _outcome("BLOCKED","PROCEDURE_SCOPE_INVALID",task,versions,run,priority)
    cur.execute(
        """SELECT e.trust_level,e.payload FROM events e
           WHERE e.event_id=%s AND e.user_id=%s AND e.instance_id=%s""",
        (run["created_event_id"],user_id,instance_id),
    )
    proof=cur.fetchone()
    if proof is None or proof["trust_level"]!="AUTHENTICATED_USER":
        return _outcome("BLOCKED","SOURCE_UNVERIFIED",task,versions,run,priority)
    # A Goal's explicitly selected strategy is not interchangeable with
    # an unrelated generic procedure. If no personalized variant ties the
    # run to the new strategy, it needs a renewed domain-owned decision.
    cur.execute(
        """SELECT strategy_id FROM goal_strategy_selections
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s
           ORDER BY goal_version DESC LIMIT 1""",
        (task["goal_id"],user_id,instance_id),
    )
    chosen=cur.fetchone()
    if chosen is not None and run["variant_id"] is None:
        return _outcome("REVIEW","STRATEGY_CHANGED",task,versions,run,priority)
    if run["variant_id"] is not None:
        cur.execute(
            """SELECT v.goal_id,v.strategy_id,v.current_revision
               FROM personalized_procedures v
               WHERE v.variant_id=%s AND v.user_id=%s AND v.instance_id=%s
                 AND v.template_id=%s""",
            (run["variant_id"],user_id,instance_id,run["template_id"]),
        )
        variant=cur.fetchone()
        if variant is None or variant["current_revision"]!=run["variant_revision"]:
            return _outcome("REVIEW","PROCEDURE_REVISION_CHANGED",task,versions,run,priority)
        # Generic variants cannot silently stand in for a newly selected
        # Goal strategy. Only a Goal/Strategy-bound owner-approved variant
        # can discharge that relationship.
        if chosen is not None and variant["goal_id"] is None:
            return _outcome("REVIEW","STRATEGY_CHANGED",task,versions,run,priority)
        if variant["goal_id"] is not None:
            if variant["goal_id"]!=task["goal_id"]:
                return _outcome("BLOCKED","PROCEDURE_SCOPE_INVALID",task,versions,run,priority)
            cur.execute(
                """SELECT strategy_id FROM goal_strategy_selections
                   WHERE goal_id=%s AND user_id=%s AND instance_id=%s
                   ORDER BY goal_version DESC LIMIT 1""",
                (variant["goal_id"],user_id,instance_id),
            )
            selected=cur.fetchone()
            if selected is None or selected["strategy_id"]!=variant["strategy_id"]:
                return _outcome("BLOCKED","STRATEGY_CHANGED",task,versions,run,priority)
    from .procedure_contribution import procedure_revision_issue
    issue=procedure_revision_issue(cur,user_id,instance_id,run["run_id"],task["goal_id"])
    if issue is not None:
        return _outcome("REVIEW",issue,task,versions,run,priority)
    cur.execute(
        """SELECT 1 FROM procedure_run_steps
           WHERE run_id=%s AND user_id=%s AND instance_id=%s
             AND executor='AGENT' AND capability=%s
             AND status IN ('NOT_STARTED','FAILED','BLOCKED')
           LIMIT 1""",
        (run["run_id"],user_id,instance_id,task["capability"]),
    )
    if cur.fetchone() is None:
        return _outcome("BLOCKED","STEP_CAPABILITY_MISMATCH",task,versions,run,priority)
    return _outcome("ELIGIBLE","VALIDATED",task,versions,run,priority)


def validate_task_batch(cur,user_id:UUID,instance_id:UUID,
                        after_id:UUID|None,limit:int)->tuple[dict,...]:
    if not 1<=limit<=64:
        raise ValueError("ALIGN-01 task batch must be 1..64")
    # P3 graph owner serializes priority, prerequisites and confirmation
    # updates; there are no model calls inside this short transaction.
    _graph_read_lock(
        cur,TrustedActor(user_id=user_id,source_id="background.alignment"),
        instance_id,
    )
    cur.execute(
        """SELECT * FROM goal_tasks
           WHERE user_id=%s AND instance_id=%s
             AND (%s::uuid IS NULL OR task_id>%s::uuid)
           ORDER BY task_id LIMIT %s FOR SHARE""",
        (user_id,instance_id,after_id,after_id,limit),
    )
    tasks=cur.fetchall()
    if not tasks:
        return ()
    # Existing ALIGN prohibits a cross-Goal personalized variant; the
    # Task's Goal is the only eligible binding here (the execution gate
    # still checks both bindings). Lock the union across the whole batch
    # BEFORE taking Memory, never acquire a second Goal lock afterwards.
    actor=TrustedActor(user_id=user_id,source_id="background.alignment")
    lineages,contexts=lock_dependency_reads(
        cur,actor,instance_id,[task["goal_id"] for task in tasks])
    lock_scope(cur,user_id,instance_id)
    by_root={ctx[0]:dependency_alignment_snapshot(cur,actor,(ctx,))
             for ctx in contexts}
    results=[]
    for task in tasks:
        root=lineages[task["goal_id"]][-1]["goal_id"]
        blocker,pins=by_root[root]
        review=validate_task_alignment(cur,user_id,instance_id,task,dependency=blocker)
        results.append((task,{**review,"goal_dependency_pins":pins}))
    return tuple(results)
