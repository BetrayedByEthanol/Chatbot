"""Procedure-owned exact contribution review of material private revisions.

Reviewing a method is neither a new Goal nor an execution grant. Historical
versions and runs stay pinned. Revised Goal-linked and Task-bound standalone
methods require their appropriate contribution review for autonomous use;
linked initial methods also require current selection evidence. Independently
approved Foreground guidance and shared pinned methods retain prior policy.
"""
from uuid import UUID,uuid4

from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_alignment import goal_alignment
from .goal_contribution import _signature,_latest_evidence_id,_pins_current
from .goal_outcome import _locked_lineage
from .goal_state import _read_selected
from .operation_contracts import require_idle
from .procedure_contracts import (
    ReviewProcedureContributionCommand,ProcedureContributionView,ProcedureChangeResult,
)
from .procedure_state import _command,_publish,_variant_revision,_definition,_render_plan
from .procedure_obstacle_context import (
    obstacle_context,obstacle_digest,latest_relevant_report,legacy_context_covered,
)
from .runtime import VersionConflict
from .workflow_evidence import current,lock_scope,require_command_source,source_current,retained_review_current


def _selection(cur,variant):
    cur.execute(
        """SELECT s.*,e.event_type,e.trust_level,e.payload
           FROM goal_strategy_selections s JOIN events e ON e.event_id=s.event_id
             AND e.user_id=s.user_id AND e.instance_id=s.instance_id
           WHERE s.goal_id=%s AND s.user_id=%s AND s.instance_id=%s
           ORDER BY s.goal_version DESC LIMIT 1""",
        (variant["goal_id"],variant["user_id"],variant["instance_id"]))
    return cur.fetchone()


def _selection_current(cur,variant,selection):
    if (selection is None or selection["strategy_id"]!=variant["strategy_id"]
        or selection["event_type"]!="goal.strategy.selected.v1"
        or selection["trust_level"]!="AUTHENTICATED_USER"):
        return False
    payload=selection["payload"]
    if (not isinstance(payload,dict) or payload.get("goal_id")!=str(variant["goal_id"])
        or payload.get("strategy_id")!=str(variant["strategy_id"])
        or payload.get("goal_version")!=selection["goal_version"]
        or payload.get("source_turn_id")!=str(selection["source_turn_id"])):
        return False
    try:
        approval=UUID(payload["approval_turn_id"])
    except (ValueError,TypeError,KeyError,AttributeError):
        return False
    if approval==selection["source_turn_id"] or not source_current(
        cur,variant["user_id"],variant["instance_id"],selection["source_conversation_id"],
        selection["source_turn_id"],approval):
        return False
    cur.execute(
        """SELECT source_conversation_id,source_turn_id FROM goal_strategies
           WHERE strategy_id=%s AND goal_id=%s AND user_id=%s AND instance_id=%s""",
        (variant["strategy_id"],variant["goal_id"],variant["user_id"],variant["instance_id"]))
    strategy=cur.fetchone()
    if strategy is None or not source_current(cur,variant["user_id"],variant["instance_id"],
            strategy["source_conversation_id"],strategy["source_turn_id"]):
        return False
    cur.execute("SELECT strategy_research_usable(%s,%s,%s) AS eligible",
                (variant["user_id"],variant["instance_id"],variant["strategy_id"]))
    return bool(cur.fetchone()["eligible"])


def _latest(cur,variant):
    cur.execute(
        """SELECT r.*,e.event_type,e.trust_level,e.payload
           FROM procedure_contribution_reviews r JOIN events e
             ON e.event_id=r.event_id AND e.user_id=r.user_id AND e.instance_id=r.instance_id
           WHERE r.variant_id=%s AND r.variant_revision=%s AND r.user_id=%s AND r.instance_id=%s
           ORDER BY r.review_revision DESC LIMIT 1""",
        (variant["variant_id"],variant["current_revision"],variant["user_id"],variant["instance_id"]))
    return cur.fetchone()


def _payload(row):
    return {**{k:str(row[k]) for k in ("review_id","variant_id","goal_id","selection_id",
                          "source_conversation_id","source_turn_id","approval_turn_id")},
            **{k:row[k] for k in ("variant_revision","reviewed_goal_version","goal_signature",
                                  "review_revision","goal_quote","method_quote","reason")},
            "previous_review_id":str(row["previous_review_id"]) if row["previous_review_id"] else None,
            **({"reviewed_report_id":str(row["reviewed_report_id"])}
               if row.get("reviewed_report_id") is not None else {}),
            **({"obstacle_context_sha256":row["obstacle_context_sha256"]}
               if row.get("obstacle_context_sha256") is not None else {}),
            **({"decision":"RETIRE"} if row.get("decision")=="RETIRE" else {}),
            "goal_changed":False,"procedure_changed":False,"dispatch_authorized":False}


def _report_context_current(cur,variant,goal,row):
    """Exact relevant obstacle inventory plus historical review report pin."""
    context=obstacle_context(cur,goal,variant)
    if context is None:
        return False
    version=row["reviewed_goal_version"]
    report=row.get("reviewed_report_id")
    digest=row.get("obstacle_context_sha256")
    if digest is not None:
        if obstacle_digest(context)!=digest:
            return False
        prior=latest_relevant_report(cur,goal,context,version)
    else:
        cur.execute(
            """SELECT evidence_id FROM goal_evidence WHERE goal_id=%s AND user_id=%s
               AND instance_id=%s AND goal_version<=%s
               ORDER BY goal_version DESC,evidence_id LIMIT 1""",
            (goal["goal_id"],goal["user_id"],goal["instance_id"],version))
        saved=cur.fetchone()
        prior=saved["evidence_id"] if saved else None
        if not legacy_context_covered(context,version,report):
            return False
    return report==prior and (report is None or _pins_current(
        cur,goal,(report,),require_latest=False))


def _current(cur,variant,goal,selection,row):
    return bool(row and row.get("decision","ACCEPT")=="ACCEPT" and goal and selection
        and retained_review_current(cur,variant["user_id"],variant["instance_id"],row["review_id"],"procedure_contribution")
        and row["goal_id"]==variant["goal_id"]==goal["goal_id"]
        and row["variant_revision"]==variant["current_revision"]
        and row["selection_id"]==selection["selection_id"]
        and selection["goal_version"]<=row["reviewed_goal_version"]<=goal["version"]
        and row["goal_signature"]==_signature(goal)
        and _report_context_current(cur,variant,goal,row)
        and row["event_type"]=="procedure.contribution.reviewed.v1"
        and row["trust_level"]=="AUTHENTICATED_USER" and row["payload"]==_payload(row)
        and _selection_current(cur,variant,selection)
        and current(cur,variant["user_id"],variant["instance_id"],"variant",
                    variant["variant_id"],variant["current_revision"])
        and source_current(cur,variant["user_id"],variant["instance_id"],
                           row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"]))


def _required(variant):
    return variant["goal_id"] is not None and variant["current_revision"]>=2


def read_procedure_contribution(connection,actor,instance_id,variant_id):
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        variant=_variant_revision(cur,actor,instance_id,variant_id,for_update=False)
        goal=(_locked_lineage(cur,actor,instance_id,variant["goal_id"],write=False)[0]
              if variant["goal_id"] is not None else None)
        lock_scope(cur,actor.user_id,instance_id)
        selection=_selection(cur,variant) if goal is not None else None
        row=_latest(cur,variant) if _required(variant) else None
        aligned=goal is not None and goal_alignment(cur,actor.user_id,instance_id,
                                                    goal["goal_id"])[0]=="ELIGIBLE"
        state=("NOT_REQUIRED" if not _required(variant)
               else "CURRENT" if aligned and _current(cur,variant,goal,selection,row)
               else "REASSESSMENT_REQUIRED" if row else "UNREVIEWED")
        context=obstacle_context(cur,goal,variant) if goal is not None else ()
        return ProcedureContributionView(variant_id=variant_id,revision=variant["current_revision"],
            goal_id=variant["goal_id"],goal_version=goal["version"] if goal else None,
            selection_id=selection["selection_id"] if selection else None,
            latest_review_id=row["review_id"] if row else None,state=state,
            latest_decision=row["decision"] if row else None,
            reviewed_selection_id=row["selection_id"] if row else None,
            reviewed_report_id=row["reviewed_report_id"] if row else None,
            latest_goal_report_id=_latest_evidence_id(cur,goal) if goal else None,
            obstacle_context_sha256=obstacle_digest(context) if goal else None,
            obstacles=context or (),obstacle_context_available=context is not None)


def review_procedure_contribution(connection,actor,command:ReviewProcedureContributionCommand):
    """Append an exact review, serialized with the existing variant owner."""
    if type(command) is not ReviewProcedureContributionCommand:
        raise TypeError("expected validated Procedure contribution review")
    def apply(cur,receipt):
        # Same variant-before-Goal ordering as the private revision owner.
        variant=_variant_revision(cur,actor,command.instance_id,command.variant_id,for_update=True)
        if (not _required(variant) or variant["goal_id"]!=command.goal_id
            or variant["current_revision"]!=command.expected_revision):
            raise VersionConflict("procedure contribution revision or goal changed")
        goal=_locked_lineage(cur,actor,command.instance_id,command.goal_id,write=False)[0]
        if goal["version"]!=command.expected_goal_version:
            raise VersionConflict("procedure contribution goal version changed")
        selection=_selection(cur,variant)
        prior=_latest(cur,variant)
        if (prior["review_id"] if prior else None)!=command.expected_previous_review_id:
            raise VersionConflict("procedure contribution review head changed")
        retiring=command.decision=="RETIRE"
        if retiring:
            if prior is None or prior["decision"]!="ACCEPT" or prior["selection_id"]!=command.selection_id:
                raise VersionConflict("retirement requires exact accepted method review")
        elif selection is None or selection["selection_id"]!=command.selection_id:
            raise VersionConflict("procedure contribution selection changed")
        cur.execute(
            """SELECT count(*) AS n FROM conversation_turns
               WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
                 AND turn_id=ANY(%s) AND selection_generation=%s""",
            (actor.user_id,command.instance_id,command.conversation_id,
             [command.evidence_turn_id,command.approval_turn_id],command.expected_generation))
        if cur.fetchone()["n"]!=2:
            raise VersionConflict("procedure contribution approval generation changed")
        cur.execute(
            """SELECT * FROM personalized_procedure_revisions
               WHERE variant_id=%s AND revision=%s AND user_id=%s AND instance_id=%s""",
            (command.variant_id,command.expected_revision,actor.user_id,command.instance_id))
        revision=cur.fetchone()
        if revision is None:
            raise VersionConflict("procedure contribution revision missing")
        definition=_definition(cur,variant["template_id"],revision["template_version"],variant["persona_id"])
        steps,_=_render_plan(cur,definition,variant["persona_id"],revision["parameters"],
                             revision["step_text_overrides"],revision["adaptation_reason"])
        if not retiring and (not any(command.goal_quote.casefold() in goal[k].casefold()
                    for k in ("desired_outcome","success_criterion"))
            or not any(command.method_quote.casefold() in text.casefold()
                       for step in steps for text in (step.instruction,step.success_test))):
            raise VersionConflict("procedure contribution needs exact goal and rendered method quotes")
        digest=command.obstacle_context_sha256
        report=None
        if not retiring:
            context=obstacle_context(cur,goal,variant)
            if context is None:
                raise VersionConflict("procedure obstacle context exceeds budget")
            report=_latest_evidence_id(cur,goal)
            if digest is not None:
                if digest!=obstacle_digest(context):
                    raise VersionConflict("procedure obstacle context changed")
                report=latest_relevant_report(cur,goal,context,goal["version"])
            elif not legacy_context_covered(context,goal["version"],report):
                raise VersionConflict("explicit procedure obstacle context review required")
        row=dict(review_id=uuid4(),variant_id=command.variant_id,variant_revision=command.expected_revision,
                 goal_id=command.goal_id,selection_id=command.selection_id,
                 reviewed_goal_version=goal["version"],goal_signature=_signature(goal),
                 reviewed_report_id=report,obstacle_context_sha256=digest,decision=command.decision,
                 review_revision=prior["review_revision"]+1 if prior else 1,
                 previous_review_id=command.expected_previous_review_id,goal_quote=command.goal_quote,
                 method_quote=command.method_quote,reason=command.reason,
                 source_conversation_id=command.conversation_id,source_turn_id=command.evidence_turn_id,
                 approval_turn_id=command.approval_turn_id)
        event=_publish(cur,actor,command.instance_id,"procedure.contribution.reviewed.v1",_payload(row),receipt)
        cur.execute(
            """INSERT INTO procedure_contribution_reviews(
                 review_id,variant_id,variant_revision,user_id,instance_id,goal_id,selection_id,
                 reviewed_goal_version,goal_signature,review_revision,previous_review_id,goal_quote,
                 method_quote,reason,source_conversation_id,source_turn_id,approval_turn_id,event_id,
                 reviewed_report_id,obstacle_context_sha256,decision)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (row["review_id"],row["variant_id"],row["variant_revision"],actor.user_id,command.instance_id,
             row["goal_id"],row["selection_id"],row["reviewed_goal_version"],row["goal_signature"],
             row["review_revision"],row["previous_review_id"],row["goal_quote"],row["method_quote"],
             row["reason"],row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"],event,
             row["reviewed_report_id"],row["obstacle_context_sha256"],row["decision"]))
        lock_scope(cur,actor.user_id,command.instance_id)
        require_command_source(cur,actor,command)
        if not retiring and (goal_alignment(cur,actor.user_id,command.instance_id,command.goal_id)[0]!="ELIGIBLE"
            or not _current(cur,variant,goal,selection,_latest(cur,variant))):
            raise VersionConflict("procedure contribution evidence requires reassessment")
        return ProcedureChangeResult(entity_id=row["review_id"],revision=command.expected_revision,
                                     event_id=event,action="PROCEDURE_CONTRIBUTION_REVIEWED")
    return _command(connection,actor,command,"procedure.contribution.review.v1",apply)


def procedure_revision_issue(cur,uid,iid,run_id,goal_id):
    """Read-only live P2 gate; caller holds existing Goal and Memory fences.

    The selected persona cannot revise a method while Background execution
    holds its authority lock. This does not acquire new domain row locks.
    """
    cur.execute(
        """SELECT variant_id,variant_revision FROM procedure_runs
           WHERE run_id=%s AND user_id=%s AND instance_id=%s""",(run_id,uid,iid))
    run=cur.fetchone()
    if run is None:
        return "PROCEDURE_SCOPE_INVALID"
    if run["variant_id"] is None:
        return None
    cur.execute(
        """SELECT * FROM personalized_procedures WHERE variant_id=%s AND user_id=%s AND instance_id=%s""",
        (run["variant_id"],uid,iid))
    variant=cur.fetchone()
    if variant is None:
        return "PROCEDURE_SCOPE_INVALID"
    if variant["current_revision"]!=run["variant_revision"]:
        return "PROCEDURE_REVISION_CHANGED"
    if variant["goal_id"] is not None and variant["goal_id"]!=goal_id:
        return "PROCEDURE_SCOPE_INVALID"
    if not _required(variant):
        if variant["goal_id"] is not None and not _selection_current(cur,variant,_selection(cur,variant)):
            return "STRATEGY_CHANGED"
        if variant["goal_id"] is None and variant["current_revision"]>=2:
            from .procedure_task_contribution import task_method_state
            state,_=task_method_state(cur,uid,iid,run_id,goal_id)
            if state!="CURRENT":
                return "PROCEDURE_CONTRIBUTION_REVIEW"
        return None
    cur.execute("SELECT * FROM goal_records WHERE goal_id=%s AND user_id=%s AND instance_id=%s",
                (goal_id,uid,iid))
    goal=cur.fetchone()
    selection=_selection(cur,variant)
    if not _current(cur,variant,goal,selection,_latest(cur,variant)):
        return "PROCEDURE_CONTRIBUTION_REVIEW"
    return None
