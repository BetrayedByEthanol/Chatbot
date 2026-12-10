"""Explicit research-to-reference-to-candidate path. No inference or adoption.

The Goal owner stages exact user consent; the existing P0 scheduler admits
and completes the one registered read-only operation. Provider metadata is
untrusted data, kept separate from Knowledge and from method authority.
"""
import json

from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_contracts import (
    ResearchExternalStrategiesCommand,ProposeExternalResearchStrategyCommand,
    ExternalResearchPin,GoalCommandResult,ProposeSynthesizedStrategyCommand,ResearchGoalTaskCommand,
)
from .goal_state import _command,_publish,_read_selected
from .goal_outcome import _locked_lineage,_goal_source_current
from .strategy_research import _current_approval
from .external_research_contracts import (
    RESEARCH_OPERATION,RESEARCH_RESOURCE,RESULT_TTL_DAYS,ExternalResearchView,
    ResearchReference,encode_references,digest,result_ref,
)
from .external_research_provider import search_crossref
from .external_research_gate import require_external_stage,require_external_evidence
from .operation_contracts import (
    EnqueueOperation,EffectClass,OperationLease,StaleOperation,
    require_claim,require_current_authority,require_idle,
)
from .operation_scheduler import enqueue_operation,claim_operation
from .operation_control import complete_operation,fail_operation,acknowledge_cancel
from .capability_policy import require_operation_capability
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import lock_scope


def stage_external_research(connection,actor,command:ResearchExternalStrategiesCommand):
    """Stage exact approved query; no provider call or scheduler mutation."""
    if type(command) not in (ResearchExternalStrategiesCommand,ResearchGoalTaskCommand):
        raise TypeError("validated external research command required")
    _require_actor(actor)
    if actor.application_session_id is not None:
        raise PermissionDenied("application session has no durable research admission grant")

    def apply(cur,who,cmd,receipt):
        task_stage=None
        if type(cmd) is ResearchGoalTaskCommand:
            from .goal_research_task import lock_research_task
            task_stage=lock_research_task(cur,who,cmd.instance_id,cmd.goal_id,cmd.task_id,
                                         cmd.expected_task_version,cmd.query,staging=True)
            lineage=task_stage[1]
        else:
            lineage=_locked_lineage(cur,who,cmd.instance_id,cmd.goal_id,write=False)
        if (lineage[0]["version"]!=cmd.expected_goal_version
                or any(g["status"]!="ACTIVE" or g["creation_authority"]!="USER_APPROVED" for g in lineage)):
            raise VersionConflict("research requires a current directly approved active goal lineage")
        cur.execute("SELECT 1 FROM external_strategy_research WHERE research_id=%s",(cmd.research_id,))
        if cur.fetchone() is not None:
            raise VersionConflict("research identifier already used")
        event=_publish(cur,who,cmd.instance_id,"goal.external_research.staged.v1",{
            "research_id":str(cmd.research_id),"goal_id":str(cmd.goal_id),
            "goal_version":cmd.expected_goal_version,"provider":cmd.provider,
            "query_sha256":digest(cmd.query),"source_turn_id":str(cmd.evidence_turn_id),
            "approval_turn_id":str(cmd.approval_turn_id),"dispatch_authorized":False,
            **({"task_id":str(cmd.task_id),"task_version":cmd.expected_task_version,
                "context_review_sha256":digest(cmd.context_review)}
               if task_stage is not None else {}),
        },receipt)
        cur.execute(
            """INSERT INTO external_strategy_research(
                   research_id,goal_id,user_id,instance_id,goal_version,selection_generation,
                   provider,query,source_conversation_id,source_turn_id,approval_turn_id,event_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (cmd.research_id,cmd.goal_id,who.user_id,cmd.instance_id,cmd.expected_goal_version,
             cmd.expected_generation,cmd.provider,cmd.query,cmd.conversation_id,
             cmd.evidence_turn_id,cmd.approval_turn_id,event))
        if task_stage is not None:
            cur.execute(
                """INSERT INTO goal_research_task_grants(
                       research_id,task_id,goal_id,user_id,instance_id,task_version,context_review)
                   VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (cmd.research_id,cmd.task_id,cmd.goal_id,who.user_id,cmd.instance_id,
                 cmd.expected_task_version,cmd.context_review))
        lock_scope(cur,who.user_id,cmd.instance_id)
        _current_approval(cur,who,cmd)
        if task_stage is not None:
            from .goal_research_task import require_task_evidence
            require_task_evidence(cur,who,cmd.instance_id,task_stage)
        if any(not _goal_source_current(cur,g) for g in lineage):
            raise VersionConflict("external research goal evidence requires reassessment")
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=cmd.expected_goal_version,
            action="EXTERNAL_RESEARCH_STAGED",event_id=event,entity_id=cmd.research_id)
    return _command(connection,actor,command,"goal.external_research.stage.v1",apply)


def research_operation(command:ResearchExternalStrategiesCommand):
    """Exact P0 admission shape; never inferred from provider content."""
    task_fields=(dict(task_id=command.task_id,input_versions={"task":command.expected_task_version})
                 if type(command) is ResearchGoalTaskCommand else {})
    return EnqueueOperation(operation_id=command.research_id,instance_id=command.instance_id,
        expected_generation=command.expected_generation,idempotency_key=f"external-research:{command.research_id}",
        operation_type=RESEARCH_OPERATION,effect_class=EffectClass.READ_ONLY,
        resources={RESEARCH_RESOURCE:1},capabilities=(RESEARCH_OPERATION,),
        concurrency_group=f"external-research:{command.instance_id}",timeout_seconds=60,max_attempts=1,
        **task_fields)


def request_external_research(connection,actor,command:ResearchExternalStrategiesCommand):
    """Stage then admit. Replay repairs a stage interrupted before enqueue.

    A missing pool or revoked goal can leave a staged request without an
    Operation; that is not execution permission or an automatic retry.
    """
    stage_external_research(connection,actor,command)
    return enqueue_operation(connection,actor,research_operation(command))


def _failure(connection,lease,reason):
    try:
        fail_operation(connection,lease,reason=reason)
    except StaleOperation:
        # A concurrent cancellation may have won. Only P0 can acknowledge
        # cancellation; otherwise leave a revoked/expired lease to recovery.
        try:
            acknowledge_cancel(connection,lease)
        except StaleOperation:
            pass


def run_one_external_research(connection,*,worker_id,provider=search_crossref,lease_seconds=60):
    """Claim only the registered research operation; no network under locks."""
    require_idle(connection)
    lease=claim_operation(connection,worker_id=worker_id,capabilities=(RESEARCH_OPERATION,),
        operation_types=(RESEARCH_OPERATION,),lease_seconds=lease_seconds)
    if lease is None:
        return None
    try:
        with connection.transaction():
            with connection.cursor(row_factory=dict_row) as cur:
                row=require_claim(cur,lease)
                require_current_authority(cur,row)
                stage=require_external_stage(cur,row)
                require_external_evidence(cur,stage)
                require_operation_capability(cur,row)
                require_claim(cur,lease)
                query=stage[0]["query"]
    except (PermissionDenied,VersionConflict,StaleOperation):
        _failure(connection,lease,"research authorization no longer current")
        return lease
    try:
        # Only the approved query crosses the provider boundary. Never send
        # profile, goal content, user IDs, source turn or approval text.
        payload=encode_references(provider(query))
    except Exception as exc:
        _failure(connection,lease,f"research provider failed: {type(exc).__name__}")
        return lease
    try:
        with connection.transaction():
            with connection.cursor(row_factory=dict_row) as cur:
                row=require_claim(cur,lease)
                require_current_authority(cur,row)
                stage=require_external_stage(cur,row)
                require_external_evidence(cur,stage)
                require_operation_capability(cur,row)
                require_claim(cur,lease)
                cur.execute(
                    """WITH stamp AS (SELECT clock_timestamp() AS ts)
                       INSERT INTO external_strategy_research_results(
                           research_id,claim_generation,user_id,instance_id,payload,
                           content_sha256,retrieved_at,expires_at)
                       SELECT %s,%s,%s,%s,%s,%s,stamp.ts,stamp.ts+(%s*interval '1 day')
                       FROM stamp""",
                    (lease.operation_id,lease.claim_generation,lease.user_id,lease.instance_id,
                     payload,digest(payload),RESULT_TTL_DAYS))
        # P0 completion again checks the exact attempt, lease and current
        # approval. A persisted orphan attempt is never an eligible result.
        complete_operation(connection,lease,result_ref=result_ref(lease.operation_id,lease.claim_generation))
    except (PermissionDenied,VersionConflict,StaleOperation):
        _failure(connection,lease,"research evidence or authority changed during execution")
    return lease


def _result(cur,user_id,instance_id,research_id,generation):
    cur.execute(
        """SELECT payload,content_sha256,retrieved_at,expires_at
           FROM external_strategy_research_results
           WHERE research_id=%s AND claim_generation=%s AND user_id=%s AND instance_id=%s
             AND external_research_result_current(user_id,instance_id,research_id,claim_generation)""",
        (research_id,generation,user_id,instance_id))
    row=cur.fetchone()
    if row is None:
        return None,()
    try:
        data=json.loads(row["payload"])
        if encode_references(data)!=row["payload"] or digest(row["payload"])!=row["content_sha256"]:
            return None,()
        return row,tuple(ResearchReference.model_validate(item) for item in data)
    except (ValueError,TypeError):
        return None,()


def _job(cur,user_id,instance_id,research_id):
    cur.execute(
        """SELECT j.*,o.status AS operation_status,o.claim_generation
           FROM external_strategy_research j LEFT JOIN operations o ON o.operation_id=j.research_id
             AND o.user_id=j.user_id AND o.instance_id=j.instance_id
           WHERE j.research_id=%s AND j.user_id=%s AND j.instance_id=%s""",
        (research_id,user_id,instance_id))
    job=cur.fetchone()
    if job is None:
        raise PermissionDenied("research outside authenticated scope")
    return job


def read_external_research(connection,actor,instance_id,research_id):
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _read_selected(cur,actor,instance_id)
            job=_job(cur,actor.user_id,instance_id,research_id)
            lock_scope(cur,actor.user_id,instance_id)
            status=job["operation_status"] or "STAGED"
            args=(research_id,job["goal_id"],job["goal_version"])
            if status!="COMPLETED":
                return ExternalResearchView(*args,status)
            result,references=_result(cur,actor.user_id,instance_id,research_id,job["claim_generation"])
            if result is None:
                return ExternalResearchView(*args,"SOURCE_UNAVAILABLE")
            pins=tuple(ExternalResearchPin(research_id=research_id,
                claim_generation=job["claim_generation"],ordinal=i,content_sha256=result["content_sha256"])
                for i in range(1,len(references)+1))
            return ExternalResearchView(*args,"REFERENCES_AVAILABLE" if references else "NO_ELIGIBLE_SOURCE",
                references,pins,result["retrieved_at"],result["expires_at"])


def require_research_goal_evidence(cur,actor,instance_id,goal_id):
    """Called after the owner has locked the full Goal ancestry, under Memory."""
    # Do not acquire another domain lock after the Memory fence. The
    # already locked ancestry is stable for the entire owner transaction.
    from .goal_outcome import _read_lineage
    chain=_read_lineage(cur,actor,instance_id,goal_id)
    for entry in chain:
        cur.execute(
            """SELECT * FROM goal_records WHERE goal_id=%s AND user_id=%s AND instance_id=%s""",
            (entry["goal_id"],actor.user_id,instance_id))
        goal=cur.fetchone()
        if goal is None or goal["status"]!="ACTIVE" or not _goal_source_current(cur,goal):
            raise VersionConflict("external research goal evidence requires reassessment")


def _candidate_pins(cur,actor,cmd):
    job=_job(cur,actor.user_id,cmd.instance_id,cmd.research_id)
    if job["goal_id"]!=cmd.goal_id or job["goal_version"]!=cmd.expected_goal_version:
        raise PermissionDenied("external research outside approved goal version")
    row,refs=_result(cur,actor.user_id,cmd.instance_id,cmd.research_id,job["claim_generation"])
    if row is None or any(p.claim_generation!=job["claim_generation"]
            or p.ordinal>len(refs) or p.content_sha256!=row["content_sha256"] for p in cmd.external_sources):
        raise VersionConflict("external research reference unavailable, stale or invalid")
    return job


def validate_external_candidate(cur,actor,goal,command:ProposeExternalResearchStrategyCommand):
    if goal["version"]!=command.expected_goal_version:
        raise VersionConflict("external research goal version changed")
    _current_approval(cur,actor,command)
    _candidate_pins(cur,actor,command)
    if isinstance(command,ProposeSynthesizedStrategyCommand):
        from .research_synthesis import validate_synthesized_candidate
        validate_synthesized_candidate(cur,actor,command)


def save_external_links(cur,actor,command,event):
    job=_candidate_pins(cur,actor,command)
    cur.execute(
        """INSERT INTO goal_strategy_research(
               strategy_id,goal_id,user_id,instance_id,goal_version,query,limitations,
               research_conversation_id,research_turn_id,research_approval_turn_id,
               proposal_conversation_id,proposal_approval_turn_id,event_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (command.strategy_id,command.goal_id,actor.user_id,command.instance_id,
         command.expected_goal_version,job["query"],command.limitations,
         job["source_conversation_id"],job["source_turn_id"],job["approval_turn_id"],
         command.conversation_id,command.approval_turn_id,event))
    cur.executemany(
        """INSERT INTO goal_strategy_external_sources(
               strategy_id,goal_id,user_id,instance_id,research_id,claim_generation,ordinal,content_sha256)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        [(command.strategy_id,command.goal_id,actor.user_id,command.instance_id,
          p.research_id,p.claim_generation,p.ordinal,p.content_sha256) for p in command.external_sources])
    if isinstance(command,ProposeSynthesizedStrategyCommand):
        from .research_synthesis import save_synthesis_link
        save_synthesis_link(cur,actor,command)
    lock_scope(cur,actor.user_id,command.instance_id)
    _current_approval(cur,actor,command)
    require_research_goal_evidence(cur,actor,command.instance_id,command.goal_id)
    _candidate_pins(cur,actor,command)
    if isinstance(command,ProposeSynthesizedStrategyCommand):
        from .research_synthesis import validate_synthesized_candidate
        validate_synthesized_candidate(cur,actor,command)
    cur.execute("SELECT strategy_research_usable(%s,%s,%s) AS eligible",
                (actor.user_id,command.instance_id,command.strategy_id))
    if not cur.fetchone()["eligible"]:
        raise VersionConflict("external research evidence requires reassessment")


def has_external_pins(cur,record):
    cur.execute(
        """SELECT 1 FROM goal_strategy_external_sources WHERE strategy_id=%s AND user_id=%s
           AND instance_id=%s LIMIT 1""",(record["strategy_id"],record["user_id"],record["instance_id"]))
    return cur.fetchone() is not None


def external_candidate_references(cur,record,*,for_suitability=False):
    function=("strategy_research_source_only_usable" if for_suitability else "strategy_research_usable")
    cur.execute(f"SELECT {function}(%s,%s,%s) AS eligible",
                (record["user_id"],record["instance_id"],record["strategy_id"]))
    if not cur.fetchone()["eligible"]:
        return ()
    cur.execute(
        """SELECT research_id,claim_generation,ordinal,content_sha256
           FROM goal_strategy_external_sources WHERE strategy_id=%s AND user_id=%s
             AND instance_id=%s ORDER BY ordinal""",
        (record["strategy_id"],record["user_id"],record["instance_id"]))
    pins=cur.fetchall()
    if not pins:
        return ()
    first=pins[0]
    row,refs=_result(cur,record["user_id"],record["instance_id"],
                     first["research_id"],first["claim_generation"])
    if row is None or any(p["research_id"]!=first["research_id"]
        or p["claim_generation"]!=first["claim_generation"]
        or p["ordinal"]>len(refs) or p["content_sha256"]!=row["content_sha256"] for p in pins):
        return ()
    return tuple(refs[p["ordinal"]-1] for p in pins)
