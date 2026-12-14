"""Local, separately authenticated contextual suitability review.

A candidate from a Task-bound external lookup needs a current reviewed
context before selection. Reference metadata or quote-pinned synthesis
alone cannot establish practical relevance, safety or effectiveness.
"""
from typing import Literal
from uuid import UUID,uuid4

from pydantic import BaseModel,ConfigDict,Field
from psycopg.rows import dict_row

from .external_research_contracts import ResearchReference,digest
from .research_synthesis_contracts import canonical
from .goal_contracts import GoalCommandResult,ReviewResearchSuitabilityCommand,ExternalResearchPin
from .goal_learning_contracts import LearningGoalPin
from .goal_state import _command,_publish,_read_selected
from .goal_outcome import _locked_lineage,_read_lineage,_goal_source_current
from .strategy_research import research_record,_current_approval
from .external_research import external_candidate_references
from .conversation import _require_actor
from .task_state import _graph_read_lock
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import lock_scope,source_current,retained_review_current


class ResearchSuitabilitySnapshot(BaseModel):
    model_config=ConfigDict(frozen=True,extra="forbid")
    goal_id:UUID
    goal_version:int
    lineage:tuple[LearningGoalPin,...]
    objective:str
    criterion:str
    strategy_id:UUID
    title:str
    approach:str
    suitability_note:str
    limitations:str
    research_id:UUID
    task_id:UUID
    task_version:int
    query:str
    disclosure_context_review:str
    pins:tuple[ExternalResearchPin,...]
    references:tuple[ResearchReference,...]
    evidence_scope:Literal["METADATA_ONLY","LICENSED_SOURCE_DRAFT"]
    synthesis_id:UUID|None=None
    synthesis_generation:int|None=None
    synthesis_sha256:str|None=None
    synthesis_input_sha256:str|None=None
    synthesis_quality_note:str|None=None
    synthesis_risks:str|None=None


class ResearchSuitabilityView(BaseModel):
    model_config=ConfigDict(frozen=True,extra="forbid")
    snapshot:ResearchSuitabilitySnapshot
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    latest_review_id:UUID|None=None
    state:Literal["UNREVIEWED","CONSIDER","DEFER","REJECT","REASSESSMENT_REQUIRED"]
    review_notes:dict[str,str]|None=None
    # Current selected-use eligibility is distinct from a new selection
    # review, whose snapshot may be stale after the Goal version advances.
    selected_review_current:bool|None=None
    strategy_changed:Literal[False]=False
    dispatch_authorized:Literal[False]=False
    independently_verified_suitability:Literal[False]=False
    independently_verified_effectiveness:Literal[False]=False


def _task_bound(cur,record):
    cur.execute(
        """SELECT DISTINCT g.research_id,g.task_id,g.task_version,g.context_review,j.query
           FROM goal_strategy_external_sources p
           JOIN goal_research_task_grants g ON g.research_id=p.research_id AND g.goal_id=p.goal_id
             AND g.user_id=p.user_id AND g.instance_id=p.instance_id
           JOIN external_strategy_research j ON j.research_id=g.research_id
             AND j.goal_id=g.goal_id AND j.user_id=g.user_id AND j.instance_id=g.instance_id
           WHERE p.strategy_id=%s AND p.goal_id=%s AND p.user_id=%s AND p.instance_id=%s""",
        (record["strategy_id"],record["goal_id"],record["user_id"],record["instance_id"]))
    rows=cur.fetchall()
    if len(rows)>1:
        raise VersionConflict("ambiguous research Task binding")
    return rows[0] if rows else None


def _snapshot(cur,actor,lineage,record,grant):
    goal=lineage[0]
    uid,iid,gid,sid=actor.user_id,goal["instance_id"],goal["goal_id"],record["strategy_id"]
    if any(g["status"]!="ACTIVE" or not _goal_source_current(cur,g) for g in lineage):
        raise VersionConflict("Goal evidence requires reassessment")
    refs=external_candidate_references(cur,record,for_suitability=True)
    if not refs:
        raise VersionConflict("research source unavailable; review strategy before selection")
    cur.execute(
        """SELECT research_id,claim_generation,ordinal,content_sha256
           FROM goal_strategy_external_sources WHERE strategy_id=%s AND goal_id=%s
             AND user_id=%s AND instance_id=%s ORDER BY ordinal""",(sid,gid,uid,iid))
    pins=tuple(ExternalResearchPin.model_validate(p) for p in cur.fetchall())
    if not pins or any(p.research_id!=grant["research_id"] for p in pins):
        raise VersionConflict("research Task candidate source mismatch")
    cur.execute(
        """SELECT title,approach,suitability_note FROM goal_strategies
           WHERE strategy_id=%s AND goal_id=%s AND user_id=%s AND instance_id=%s AND status='CANDIDATE'""",
        (sid,gid,uid,iid))
    candidate=cur.fetchone()
    if candidate is None:
        raise PermissionDenied("strategy outside approved Goal scope")
    cur.execute(
        """SELECT synthesis_id,claim_generation,content_sha256 FROM goal_strategy_synthesis_links
           WHERE strategy_id=%s AND goal_id=%s AND user_id=%s AND instance_id=%s""",(sid,gid,uid,iid))
    link=cur.fetchone()
    synthesis={}
    if link:
        from .research_synthesis import _read_result
        row,result=_read_result(cur,uid,iid,link["synthesis_id"],link["claim_generation"])
        if (row is None or row["content_sha256"]!=link["content_sha256"]
                or result.synthesis.draft is None):
            raise VersionConflict("licensed source draft requires reassessment")
        draft=result.synthesis.draft
        synthesis=dict(synthesis_id=link["synthesis_id"],synthesis_generation=link["claim_generation"],
            synthesis_sha256=link["content_sha256"],synthesis_input_sha256=result.input_sha256,
            synthesis_quality_note=draft.quality_note,synthesis_risks=draft.risks)
    return ResearchSuitabilitySnapshot(goal_id=gid,goal_version=goal["version"],
        lineage=tuple(LearningGoalPin(goal_id=g["goal_id"],version=g["version"]) for g in lineage),
        objective=goal["desired_outcome"],criterion=goal["success_criterion"],
        strategy_id=sid,**candidate,limitations=record["limitations"],
        research_id=grant["research_id"],task_id=grant["task_id"],task_version=grant["task_version"],
        query=grant["query"],disclosure_context_review=grant["context_review"],pins=pins,references=refs,
        evidence_scope="LICENSED_SOURCE_DRAFT" if link else "METADATA_ONLY",**synthesis)


def _encoded(snapshot):
    return canonical(snapshot.model_dump(mode="json"))


def _latest(cur,record):
    cur.execute(
        """SELECT r.*,e.event_type,e.trust_level,e.payload FROM goal_research_suitability_reviews r
           JOIN events e ON e.event_id=r.event_id AND e.user_id=r.user_id AND e.instance_id=r.instance_id
           WHERE r.strategy_id=%s AND r.goal_id=%s AND r.user_id=%s AND r.instance_id=%s
           ORDER BY r.review_revision DESC LIMIT 1""",
        (record["strategy_id"],record["goal_id"],record["user_id"],record["instance_id"]))
    return cur.fetchone()


def _event(row):
    return dict(review_id=str(row["review_id"]),goal_id=str(row["goal_id"]),
        strategy_id=str(row["strategy_id"]),goal_version=row["goal_version"],
        review_revision=row["review_revision"],snapshot_sha256=row["snapshot_sha256"],
        notes_sha256=row["notes_sha256"],decision=row["decision"],
        previous_review_id=str(row["previous_review_id"]) if row["previous_review_id"] else None,
        source_turn_id=str(row["source_turn_id"]),approval_turn_id=str(row["approval_turn_id"]),
        independently_verified_suitability=False,independently_verified_effectiveness=False,
        dispatch_authorized=False,strategy_changed=False)


def _current(cur,record,snapshot,row):
    if row is None:
        return False
    encoded=_encoded(snapshot)
    return (row["snapshot"]==encoded and row["snapshot_sha256"]==digest(encoded)
        and retained_review_current(cur,record["user_id"],record["instance_id"],row["review_id"],"research_suitability")
        and row["notes_sha256"]==digest(row["notes"])
        and row["event_type"]=="goal.research.suitability_reviewed.v1"
        and row["trust_level"]=="AUTHENTICATED_USER" and row["payload"]==_event(row)
        and source_current(cur,record["user_id"],record["instance_id"],row["source_conversation_id"],
                           row["source_turn_id"],row["approval_turn_id"]))


def _target(cur,actor,instance_id,goal_id,strategy_id):
    record=research_record(cur,actor,instance_id,goal_id,strategy_id)
    grant=_task_bound(cur,record) if record else None
    if grant is None:
        raise PermissionDenied("suitability review requires a Task-bound external candidate")
    return record,grant


def read_research_suitability(connection,actor,instance_id,goal_id,strategy_id):
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        _graph_read_lock(cur,actor,instance_id)
        lineage=_locked_lineage(cur,actor,instance_id,goal_id,write=False)
        record,grant=_target(cur,actor,instance_id,goal_id,strategy_id)
        lock_scope(cur,actor.user_id,instance_id)
        snapshot=_snapshot(cur,actor,lineage,record,grant)
        row=_latest(cur,record)
        eligible=_current(cur,record,snapshot,row)
        import json
        cur.execute(
            """SELECT strategy_id,research_selection_review_current(user_id,instance_id,strategy_id) AS eligible
               FROM goal_strategy_selections WHERE goal_id=%s AND user_id=%s AND instance_id=%s
               ORDER BY goal_version DESC LIMIT 1""",(goal_id,actor.user_id,instance_id))
        selection=cur.fetchone()
        return ResearchSuitabilityView(snapshot=snapshot,snapshot_sha256=digest(_encoded(snapshot)),
            selected_review_current=selection["eligible"] if selection and selection["strategy_id"]==strategy_id else None,
            latest_review_id=row["review_id"] if row else None,
            state=row["decision"] if eligible else "REASSESSMENT_REQUIRED" if row else "UNREVIEWED",
            review_notes=json.loads(row["notes"]) if eligible else None)


def review_research_suitability(connection,actor,command:ReviewResearchSuitabilityCommand):
    if type(command) is not ReviewResearchSuitabilityCommand:
        raise TypeError("expected validated research suitability review")
    def apply(cur,who,cmd,receipt):
        _graph_read_lock(cur,who,cmd.instance_id)
        lineage=_locked_lineage(cur,who,cmd.instance_id,cmd.goal_id,write=True)
        if lineage[0]["version"]!=cmd.expected_goal_version:
            raise VersionConflict("research suitability Goal version changed")
        record,grant=_target(cur,who,cmd.instance_id,cmd.goal_id,cmd.strategy_id)
        prior=_latest(cur,record)
        if (prior["review_id"] if prior else None)!=cmd.expected_previous_review_id:
            raise VersionConflict("suitability review must supersede the latest decision")
        snapshot=_snapshot(cur,who,lineage,record,grant)
        encoded=_encoded(snapshot)
        if digest(encoded)!=cmd.snapshot_sha256:
            raise VersionConflict("research suitability snapshot changed")
        notes=canonical({key:getattr(cmd,key) for key in
            ("context","relevance","evidence_limits","risks","feasibility","alternatives")})
        row=dict(review_id=uuid4(),goal_id=cmd.goal_id,strategy_id=cmd.strategy_id,
            goal_version=cmd.expected_goal_version,review_revision=prior["review_revision"]+1 if prior else 1,
            previous_review_id=cmd.expected_previous_review_id,snapshot_sha256=cmd.snapshot_sha256,
            notes_sha256=digest(notes),decision=cmd.decision,
            source_turn_id=cmd.evidence_turn_id,approval_turn_id=cmd.approval_turn_id)
        event=_publish(cur,who,cmd.instance_id,"goal.research.suitability_reviewed.v1",_event(row),receipt)
        cur.execute(
            """INSERT INTO goal_research_suitability_reviews(
                   review_id,strategy_id,goal_id,user_id,instance_id,goal_version,review_revision,
                   previous_review_id,snapshot,snapshot_sha256,notes,notes_sha256,decision,
                   source_conversation_id,source_turn_id,approval_turn_id,event_id)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (row["review_id"],cmd.strategy_id,cmd.goal_id,who.user_id,cmd.instance_id,
             row["goal_version"],row["review_revision"],row["previous_review_id"],
             encoded,row["snapshot_sha256"],notes,row["notes_sha256"],cmd.decision,
             cmd.conversation_id,cmd.evidence_turn_id,cmd.approval_turn_id,event))
        lock_scope(cur,who.user_id,cmd.instance_id)
        _current_approval(cur,who,cmd)
        if _encoded(_snapshot(cur,who,lineage,record,grant))!=encoded:
            raise VersionConflict("research suitability evidence changed before commit")
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=cmd.expected_goal_version,
            action="RESEARCH_SUITABILITY_REVIEWED",entity_id=row["review_id"],event_id=event)
    return _command(connection,actor,command,"goal.research.suitability.review.v1",apply)


def require_suitability_for_selection(cur,actor,command,record):
    """Caller holds Task graph, Goal lineage and late Memory fence."""
    grant=_task_bound(cur,record)
    if grant is None:
        return
    chain=_read_lineage(cur,actor,command.instance_id,command.goal_id)
    # The Goal owner already holds every ancestry lock. No new locks.
    lineage=[]
    for entry in chain:
        cur.execute("SELECT * FROM goal_records WHERE goal_id=%s AND user_id=%s AND instance_id=%s",
                    (entry["goal_id"],actor.user_id,command.instance_id))
        lineage.append(cur.fetchone())
    snapshot=_snapshot(cur,actor,lineage,record,grant)
    row=_latest(cur,record)
    if not _current(cur,record,snapshot,row) or row["decision"]!="CONSIDER":
        raise VersionConflict("current contextual suitability review required before research strategy selection")
    return row
