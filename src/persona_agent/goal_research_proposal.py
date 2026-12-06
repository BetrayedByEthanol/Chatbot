"""Goal-owned, bounded research need projection; no model or provider call.

A proposal is inert until the exact Task plan is independently approved.
Revalidate the selected episode and accepted learning at Task admission.
The local objective and criterion are never inferred into a provider query.
"""
import json
from typing import Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field
from psycopg.rows import dict_row

from .external_research_contracts import RESEARCH_OPERATION,digest
from .goal_contracts import GoalOutcomeWindow
from .goal_learning_contracts import LearningGoalPin
from .goal_learning import _head,_latest,_run_sample,_snapshot,_canonical,_current_decision
from .strategy_effectiveness import _selection
from .goal_outcome import _locked_lineage,_goal_source_current
from .goal_state import _read_selected
from .conversation import _require_actor
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict
from .task_state import _graph_read_lock
from .task_contracts import CreateGoalDrivenResearchTaskCommand
from .workflow_evidence import lock_scope

Reason=Literal["NO_STRATEGY","REVIEW_ALTERNATIVES","REVIEW_EXISTING_CANDIDATES",
    "EXISTING_RESEARCH","NO_ACTIVE_GOAL","REASSESS_EVIDENCE","NO_RESEARCH_NEED"]
OFFER_REASONS=("NO_STRATEGY","REVIEW_ALTERNATIVES")


class GoalResearchProposal(BaseModel):
    model_config=ConfigDict(frozen=True,extra="forbid")
    goal_id:UUID
    goal_version:int=Field(ge=1)
    lineage:tuple[LearningGoalPin,...]
    title:str
    desired_outcome:str
    success_criterion:str
    selection_id:UUID|None=None
    learning_id:UUID|None=None
    learning_snapshot_sha256:str|None=None
    reason:Reason
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    # Always local; the user must supply the specific public query.
    query:None=None
    provider:Literal["CROSSREF"]="CROSSREF"
    task_created:Literal[False]=False
    dispatch_authorized:Literal[False]=False


def lock_proposal_inputs(cur,actor,instance_id,goal_id):
    """Caller owns Task graph; acquire bounded learning Run heads first."""
    scope=dict(goal_id=goal_id,user_id=actor.user_id,instance_id=instance_id)
    head=_head(cur,actor,instance_id,goal_id)
    latest=_latest(cur,scope) if head else None
    window=None
    if latest and latest["decision"]=="ACCEPT":
        try:
            stored=json.loads(latest["snapshot"])
            coverage=stored.get("coverage")
            window=GoalOutcomeWindow.model_validate(coverage["window"]) if coverage else None
        except (ValueError,TypeError,KeyError) as exc:
            raise VersionConflict("learning review requires reassessment") from exc
    ids=_run_sample(cur,actor,instance_id,goal_id,head,window) if latest and latest["decision"]=="ACCEPT" else ()
    if ids:
        cur.execute(
            """SELECT run_id FROM procedure_runs WHERE run_id=ANY(%s) AND user_id=%s AND instance_id=%s
               ORDER BY run_id FOR SHARE""",(list(ids),actor.user_id,instance_id))
        if {row["run_id"] for row in cur.fetchall()}!=set(ids):
            raise VersionConflict("research proposal learning sample changed")
    return head,latest,window,ids


def _projection(cur,actor,lineage,inputs,*,ignore_task_id=None):
    goal=lineage[0]
    uid,iid,gid=actor.user_id,goal["instance_id"],goal["goal_id"]
    head,latest,window,ids=inputs
    if (_head(cur,actor,iid,gid)!=head or (head and _latest(cur,goal)!=latest)
            or (latest and latest["decision"]=="ACCEPT"
                and _run_sample(cur,actor,iid,gid,head,window)!=ids)):
        raise VersionConflict("research proposal learning inputs changed")
    base=dict(goal_id=gid,goal_version=goal["version"],
        lineage=tuple(LearningGoalPin(goal_id=g["goal_id"],version=g["version"]) for g in lineage),
        title=goal["title"],desired_outcome=goal["desired_outcome"],success_criterion=goal["success_criterion"],
        selection_id=head["selection_id"] if head else None)
    if any(g["status"]!="ACTIVE" for g in lineage):
        reason="NO_ACTIVE_GOAL"
    elif not all(_goal_source_current(cur,g) for g in lineage):
        base.update(title="",desired_outcome="",success_criterion="")
        reason="REASSESS_EVIDENCE"
    else:
        cur.execute(
            """SELECT EXISTS(SELECT 1 FROM goal_tasks WHERE goal_id=%s AND user_id=%s AND instance_id=%s
                   AND capability=%s AND status<>'CANCELLED'
                   AND (%s::uuid IS NULL OR task_id<>%s)) AS present""",
            (gid,uid,iid,RESEARCH_OPERATION,ignore_task_id,ignore_task_id))
        if cur.fetchone()["present"]:
            reason="EXISTING_RESEARCH"
        elif head is None:
            cur.execute(
                """SELECT EXISTS(SELECT 1 FROM goal_strategies WHERE goal_id=%s AND user_id=%s
                       AND instance_id=%s AND status='CANDIDATE') AS present""",(gid,uid,iid))
            reason="REVIEW_EXISTING_CANDIDATES" if cur.fetchone()["present"] else "NO_STRATEGY"
        elif latest is None or latest["decision"]!="ACCEPT":
            reason="NO_RESEARCH_NEED"
        else:
            selection=_selection(cur,goal,head["selection_id"])
            snapshot=_snapshot(cur,actor,lineage,selection,ids,window)
            encoded=_canonical(snapshot)
            if not _current_decision(cur,goal,snapshot,encoded,latest):
                reason="REASSESS_EVIDENCE"
            elif snapshot.recommendation=="REVIEW_ALTERNATIVES":
                reason="REVIEW_ALTERNATIVES"
                base.update(learning_id=latest["learning_id"],learning_snapshot_sha256=latest["snapshot_sha256"])
            else:
                reason="NO_RESEARCH_NEED"
    # Serialize using the exact typed representation, including defaults.
    provisional=GoalResearchProposal(**base,reason=reason,snapshot_sha256="0"*64)
    encoded=json.dumps(provisional.model_dump(mode="json",exclude={"snapshot_sha256"}),
                       sort_keys=True,separators=(",",":"),ensure_ascii=False)
    return provisional.model_copy(update={"snapshot_sha256":digest(encoded)})


def read_proposal_in_transaction(cur,actor,instance_id,goal_id):
    _graph_read_lock(cur,actor,instance_id)
    inputs=lock_proposal_inputs(cur,actor,instance_id,goal_id)
    lineage=_locked_lineage(cur,actor,instance_id,goal_id,write=False)
    lock_scope(cur,actor.user_id,instance_id)
    return _projection(cur,actor,lineage,inputs)


def read_goal_research_proposal(connection,actor,instance_id,goal_id):
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        return read_proposal_in_transaction(cur,actor,instance_id,goal_id)


def plan_goal_driven_research(proposal,*,instance_id,expected_generation,idempotency_key,
        conversation_id,evidence_turn_id,evidence_quote,task_id,query):
    """Inert typed plan; the Task owner repeats proposal validation on approval."""
    if type(proposal) is not GoalResearchProposal or proposal.reason not in OFFER_REASONS:
        raise ValueError("current research need required")
    from .goal_research_task import research_task_plan
    plan=research_task_plan(instance_id=instance_id,expected_generation=expected_generation,
        idempotency_key=idempotency_key,conversation_id=conversation_id,evidence_turn_id=evidence_turn_id,
        evidence_quote=evidence_quote,task_id=task_id,goal_id=proposal.goal_id,
        expected_goal_version=proposal.goal_version,query=query)
    return CreateGoalDrivenResearchTaskCommand(**plan.model_dump(),
        proposal_sha256=proposal.snapshot_sha256,query=query)


def validate_proposal(cur,actor,command,lineage,inputs,*,ignore_task_id=None):
    from .goal_research_task import matches_research_plan
    cur.execute(
        """SELECT count(*) AS matching FROM conversation_turns
           WHERE conversation_id=%s AND user_id=%s AND instance_id=%s
             AND turn_id=ANY(%s) AND selection_generation=%s""",
        (command.conversation_id,actor.user_id,command.instance_id,
         [command.evidence_turn_id,command.approval_turn_id],command.expected_generation))
    if cur.fetchone()["matching"]!=2:
        raise PermissionDenied("research proposal Task needs current-generation source and approval")
    view=_projection(cur,actor,lineage,inputs,ignore_task_id=ignore_task_id)
    if view.reason not in OFFER_REASONS or view.snapshot_sha256!=command.proposal_sha256:
        raise VersionConflict("Goal-derived research proposal changed or needs reassessment")
    plan=command.model_dump()
    plan["evidence_policy"]="OPERATION_RESULT"
    if not matches_research_plan(plan,view.goal_id,command.query):
        raise PermissionDenied("Goal-derived research Task plan does not match the reviewed query")
    return view


def proposal_reply(view):
    if view.reason=="NO_STRATEGY":
        return "We don't have a strategy for this goal yet. We could research possible approaches. What public search terms would you approve? No query has been sent."
    if view.reason=="REVIEW_ALTERNATIVES":
        return "Your accepted learning review supports reviewing alternatives. We could look for additional references after considering existing options. What public search terms would you approve? No query has been sent."
    return {
        "REVIEW_EXISTING_CANDIDATES":"There are existing strategy candidates to review first. No research Task was created.",
        "EXISTING_RESEARCH":"There is already a research Task for this goal. Let's review its result or unresolved status before adding another.",
        "NO_ACTIVE_GOAL":"This goal is not active. No research Task was created.",
        "REASSESS_EVIDENCE":"The current Goal or learning evidence requires reassessment before proposing research.",
        "NO_RESEARCH_NEED":"There is no current accepted reason to propose additional research. We can review your experience first.",
    }[view.reason]
