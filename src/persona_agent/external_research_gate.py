"""P0 research gate: exact immutable stage and live Goal/Memory authority.

Lock order: selection (already fenced by P0), sorted Goal ancestry,
resource/group reservations where applicable, then Memory. No provider call
in any of these functions.
"""
import json

from .contracts import TrustedActor
from .external_research_contracts import RESEARCH_OPERATION,SYNTHESIS_OPERATION,digest,result_ref,encode_references
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import lock_scope,require_source_current


def require_external_stage(cur,op):
    if op["operation_type"]==SYNTHESIS_OPERATION:
        from .research_synthesis import require_synthesis_stage
        return require_synthesis_stage(cur,op)
    from .goal_outcome import _locked_lineage
    cur.execute(
        """SELECT j.*,e.event_type,e.trust_level,e.payload
           FROM external_strategy_research j JOIN events e ON e.event_id=j.event_id
             AND e.user_id=j.user_id AND e.instance_id=j.instance_id
           WHERE j.research_id=%s AND j.user_id=%s AND j.instance_id=%s FOR SHARE OF j""",
        (op["operation_id"],op["user_id"],op["instance_id"]))
    job=cur.fetchone()
    if (job is None or op["operation_type"]!=RESEARCH_OPERATION
            or job["selection_generation"]!=op["selection_generation"]
            or job["provider"]!="CROSSREF"
            or job["event_type"]!="goal.external_research.staged.v1"
            or job["trust_level"]!="AUTHENTICATED_USER"):
        raise PermissionDenied("external research lacks exact approved stage")
    from .research_grant_admin import require_grant_active
    require_grant_active(cur,job["user_id"],job["instance_id"],"RESEARCH_GRANT",job["research_id"])
    expected={"research_id":str(job["research_id"]),"goal_id":str(job["goal_id"]),
              "goal_version":job["goal_version"],"provider":job["provider"],
              "query_sha256":digest(job["query"]),"source_turn_id":str(job["source_turn_id"]),
              "approval_turn_id":str(job["approval_turn_id"])}
    if any(job["payload"].get(key)!=value for key,value in expected.items()):
        raise PermissionDenied("external research stage event mismatch")
    # Foreground-admitted P1 lookup is allowed to finish in the same selected
    # generation in Background, consistent with P0 FOREGROUND_ASYNC policy.
    actor=TrustedActor(user_id=job["user_id"],source_id="external.research.gate")
    cur.execute(
        """SELECT * FROM goal_research_task_grants
           WHERE research_id=%s AND user_id=%s AND instance_id=%s AND goal_id=%s""",
        (job["research_id"],job["user_id"],job["instance_id"],job["goal_id"]))
    grant=cur.fetchone()
    task_stage=None
    if grant is None:
        if op.get("task_id") is not None or op.get("input_versions") or "task_id" in job["payload"]:
            raise PermissionDenied("research operation lacks exact Task grant")
        lineage=_locked_lineage(cur,actor,job["instance_id"],job["goal_id"],write=False)
    else:
        if (op.get("task_id")!=grant["task_id"]
                or op.get("input_versions")!={"task":grant["task_version"]}
                or job["payload"].get("task_id")!=str(grant["task_id"])
                or job["payload"].get("task_version")!=grant["task_version"]
                or job["payload"].get("context_review_sha256")!=digest(grant["context_review"])):
            raise PermissionDenied("research operation Task grant mismatch")
        from .goal_research_task import lock_research_task
        task_stage=lock_research_task(cur,actor,job["instance_id"],job["goal_id"],grant["task_id"],
                                      grant["task_version"],job["query"])
        lineage=task_stage[1]
    job["_task_stage"]=task_stage
    if (lineage[0]["version"]!=job["goal_version"]
            or any(g["status"]!="ACTIVE" or g["creation_authority"]!="USER_APPROVED" for g in lineage)):
        raise VersionConflict("external research goal or ancestry changed")
    return job,lineage


def require_external_evidence(cur,stage):
    if "synthesis_id" in stage[0]:
        from .research_synthesis import require_synthesis_evidence
        return require_synthesis_evidence(cur,stage)
    from .goal_outcome import _goal_source_current
    job,lineage=stage
    lock_scope(cur,job["user_id"],job["instance_id"])
    cur.execute("""SELECT workflow_retention_dependency(%s,%s,%s,NULL,'research_authorization') AS blocked""",
                (job["user_id"],job["instance_id"],job["research_id"]))
    if cur.fetchone()["blocked"]:
        raise VersionConflict("research authorization evidence requires reassessment")
    if any(not _goal_source_current(cur,g) for g in lineage):
        raise VersionConflict("external research goal evidence requires reassessment")
    require_source_current(cur,job["user_id"],job["instance_id"],job["source_conversation_id"],
                           job["source_turn_id"],job["approval_turn_id"])
    if job.get("_task_stage") is not None:
        from .goal_research_task import require_task_evidence
        require_task_evidence(cur,TrustedActor(user_id=job["user_id"],source_id="external.research.gate"),
                              job["instance_id"],job["_task_stage"])


def require_attempt_result(cur,op,reference):
    if op["operation_type"]==SYNTHESIS_OPERATION:
        from .research_synthesis import require_synthesis_attempt
        return require_synthesis_attempt(cur,op,reference)
    if reference!=result_ref(op["operation_id"],op["claim_generation"]):
        raise VersionConflict("external research completion must reference the exact attempt")
    cur.execute(
        """SELECT payload,content_sha256 FROM external_strategy_research_results
           WHERE research_id=%s AND claim_generation=%s AND user_id=%s AND instance_id=%s
             AND expires_at>clock_timestamp()""",
        (op["operation_id"],op["claim_generation"],op["user_id"],op["instance_id"]))
    row=cur.fetchone()
    if row is None or digest(row["payload"])!=row["content_sha256"]:
        raise VersionConflict("external research attempt result missing or corrupt")
    try:
        if encode_references(json.loads(row["payload"]))!=row["payload"]:
            raise ValueError("noncanonical payload")
    except (ValueError,TypeError) as exc:
        raise VersionConflict("external research attempt result invalid") from exc
