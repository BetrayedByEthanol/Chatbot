"""P2-06 durable asynchronous cognition without hidden reasoning transcripts.

Cognition owns only MODEL_INTERPRETED, evidence-linked proposals. P0 owns
operation leases and resources; Conversation owns input/watermark; Memory,
Goals, Emotion and Relationships remain their own write authorities.
"""

import argparse
import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime,timedelta,timezone
from uuid import NAMESPACE_URL,UUID,uuid4,uuid5

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row
from pydantic import ValidationError

from .cognitive_contracts import (
    COGNITIVE_CAPABILITY, COGNITIVE_OPERATION, COGNITIVE_RESOURCE,
    CognitiveCommitted, CognitiveDraft, CognitiveNotReady, CognitiveScheduled,
    CognitiveWork, InvalidCognitiveProposal, StaleCognition, CognitiveFailureCode,
)
from .conversation import _event
from .conversation_contracts import ModelMessage,TextModelGateway,ModelUnavailable
from .lifecycle import TrustedPlatformActor
from .operation_contracts import (
    EffectClass,EnqueueOperation,OperationLease,Origin,Policy,Priority,
    require_claim,require_current_authority,require_idle,
)
from .operation_control import complete_operation,fail_operation
from .operation_scheduler import claim_operation,enqueue_operation
from .runtime import PermissionDenied,StaleSelection
from .meta_episodic import (
    prepare_pattern_candidates,pattern_prompt,admit_pattern_proposals,pattern_count,
    require_current_pattern_candidates,
)
from .memory_read_policy import eligible_summary_turn_sql
from .cognitive_lineage import reflection_lineage_current_sql
from .expectation_contracts import ExpectationVersionConflict
from .cognitive_inference import structured_request, resolve_draft, COGNITIVE_MAX_TOKENS
from .background_inference import (FailedInferenceRetry, require_failed_retry,
                                   INFERENCE_LEASE_SECONDS, failure_reason)
from .worker_diagnostics import invoke_observed,observe_attempt
from .diagnostics import DiagnosticDomain


def _range(cur,job:dict,*,project:bool=True) -> tuple[dict,...]:
    """Read a frozen contiguous source range with delivery-state validation."""
    cur.execute(
        f"""SELECT t.turn_id,t.sequence,t.status,t.created_at,
                  CASE WHEN eligible.source_eligible THEN t.temporal_context->>'local_receipt_at'
                  END AS local_receipt_at,
                  eligible.source_eligible,
                  (eligible.source_eligible AND marker.source_turn_id IS NOT NULL
                     AND marker.attention_until>statement_timestamp()) AS experience_attention,
                  CASE WHEN eligible.source_eligible THEN t.input_text ELSE '' END AS input_text,
                  CASE WHEN eligible.source_eligible THEN
                    response_lineage_range_text(r.response_id,r.user_id,r.instance_id,
                        r.knowledge_excerpt,r.response_text,%s,%s)
                  END AS response_text,
                  CASE WHEN r.delivery_status='GENERATED' AND NOT
                     response_lineage_current(r.response_id,r.user_id,r.instance_id)
                     THEN 'INVALIDATED' ELSE r.delivery_status END AS delivery_status,
                  r.selection_generation AS response_generation
           FROM conversation_turns t
           LEFT JOIN conversation_responses r ON r.turn_id=t.turn_id
           LEFT JOIN memory_experience_markers marker ON marker.source_turn_id=t.turn_id
             AND marker.user_id=t.user_id AND marker.instance_id=t.instance_id
             AND marker.conversation_id=t.conversation_id
           CROSS JOIN LATERAL (
                SELECT {eligible_summary_turn_sql() if project else "TRUE"} AS source_eligible
           ) eligible
           WHERE t.conversation_id=%s AND t.user_id=%s
             AND t.instance_id=%s AND t.sequence BETWEEN %s AND %s
           ORDER BY t.sequence""",
        (job["start_sequence"],job["end_sequence"],
         job["conversation_id"],job["user_id"],job["instance_id"],
         job["start_sequence"],job["end_sequence"]),
    )
    rows=tuple(dict(x) for x in cur.fetchall())
    if len(rows)!=job["end_sequence"]-job["start_sequence"]+1 or any(
        r["sequence"]!=job["start_sequence"]+i for i,r in enumerate(rows)
    ):
        raise StaleCognition("conversation range has missing turns")
    if any(
        row["status"]=="PENDING" or (
            row["delivery_status"]=="GENERATED"
            and row["response_generation"]==job["expected_generation"]
        ) for row in rows
    ):
        raise CognitiveNotReady("source range contains pending user response")
    # Stale-generation generated assistant text is *never* evidence of delivery.
    return rows


def _digest(rows:tuple[dict,...]) -> str:
    payload=[{
        "id":str(r["turn_id"]),"sequence":r["sequence"],
        "user":r["input_text"],"status":r["status"],
        "source_eligible":r["source_eligible"],
        **({"local_receipt_at":r["local_receipt_at"]} if r.get("local_receipt_at") else {}),
        **({"experience_attention":True} if r.get("experience_attention") else {}),
        "assistant":r["response_text"] if r["delivery_status"]=="DELIVERED"
                     else None,
    } for r in rows]
    return hashlib.sha256(
        json.dumps(payload,sort_keys=True,ensure_ascii=False,
                   separators=(",",":")).encode("utf-8")
    ).hexdigest()


def schedule_cognition(
    connection:Connection,actor:TrustedPlatformActor,
    conversation_id:UUID,instance_id:UUID,expected_generation:int,
    *,retain_recent:int=1,max_turns:int=8,min_closed_turns:int=3,
    retry_failed:bool=False,
    failed_retry:FailedInferenceRetry | None=None,
) -> CognitiveScheduled | None:
    """Serialize a safe, meaningful range; enqueue via the existing P0 runtime.

    Crash after staging but before P0 enqueue is repaired by the same call.
    A failed job is terminal: no automatic new operation is created.
    """
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor:
        raise PermissionDenied("cognitive scheduling requires trusted platform authority")
    if failed_retry is not None and not retry_failed:
        raise PermissionDenied("exact cognitive retry requires explicit retry authority")
    if retry_failed and actor.source_id!="cognition.operator":
        raise PermissionDenied("terminal cognitive retry requires explicit operator authority")
    if not 1<=max_turns<=16 or not 1<=min_closed_turns<=max_turns:
        raise ValueError("invalid cognitive range policy")
    if not 0<=retain_recent<=16 or expected_generation<1:
        raise ValueError("invalid cognitive retention or generation")
    if retain_recent == 0 and actor.source_id != "background.preparation":
        raise PermissionDenied("full-tail cognitive evaluation requires Background coordinator")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT instance_id,generation,mode
                   FROM persona_selection WHERE user_id=%s FOR SHARE""",
                (actor.user_id,),
            )
            selected=cur.fetchone()
            if (selected is None or selected["instance_id"]!=instance_id
                or selected["generation"]!=expected_generation
                or selected["mode"] not in ("FOREGROUND","BACKGROUND")):
                raise StaleSelection("cognitive scheduling requires selected persona")
            if retain_recent == 0 and selected["mode"] != "BACKGROUND":
                raise StaleSelection("full-tail cognitive evaluation requires Background mode")
            cur.execute(
                """SELECT cognitive_watermark,next_sequence FROM conversations
                   WHERE conversation_id=%s AND user_id=%s AND instance_id=%s
                   FOR UPDATE""",
                (conversation_id,actor.user_id,instance_id),
            )
            state=cur.fetchone()
            if state is None:
                raise PermissionDenied("cognitive conversation outside user/persona scope")
            start=state["cognitive_watermark"]+1
            cur.execute(
                """SELECT j.*,o.status AS operation_status
                   FROM cognitive_jobs j LEFT JOIN operations o
                       ON o.operation_id=j.operation_id
                   WHERE j.conversation_id=%s AND j.start_sequence=%s
                     AND j.expected_generation=%s
                   ORDER BY j.admission_attempt DESC LIMIT 1 FOR UPDATE OF j""",
                (conversation_id,start,expected_generation),
            )
            existing=cur.fetchone()
            status=existing["operation_status"] if existing is not None else None
            if failed_retry is not None:
                require_failed_retry(cur, failed_retry, existing, COGNITIVE_OPERATION,
                    actor.user_id, instance_id, expected_generation, selected["mode"],
                    uncommitted=existing is not None and existing["committed_at"] is None)
            if status=="FAILED" and retry_failed and existing["committed_at"] is not None:
                raise StaleCognition("failed cognition already committed; operator review required")
            withdrawal_retry=False
            if status=="CANCELLED" and retry_failed and existing["committed_at"] is None:
                from .operation_control import withdrawal_cancelled_admission
                withdrawal_retry=withdrawal_cancelled_admission(
                    cur,actor.user_id,instance_id,existing["operation_id"])
            if status is not None and not ((status=="FAILED" and retry_failed) or withdrawal_retry):
                # P0 owns automatic RETRY_WAIT and terminal status. An
                # ordinary scheduling tick never retries a FAILED operation.
                return None
            create_new=(existing is None or status=="FAILED" or withdrawal_retry)
            if create_new:
                if existing is None:
                    end=min(start+max_turns-1,
                            state["next_sequence"]-1-retain_recent)
                    if end-start+1 < min_closed_turns:
                        return None
                    attempt=1
                else:
                    # Explicit operator retry uses the frozen original range.
                    end=existing["end_sequence"]
                    attempt=existing["admission_attempt"]+1
                job={
                    "conversation_id":conversation_id,"user_id":actor.user_id,
                    "instance_id":instance_id,"expected_generation":expected_generation,
                    "start_sequence":start,"end_sequence":end,
                }
                _range(cur,job,project=False)
                op_id=uuid5(
                    NAMESPACE_URL,
                    f"persona-agent/cognition/{conversation_id}/{start}/"
                    f"{expected_generation}/{attempt}",
                )
                cur.execute(
                    """INSERT INTO cognitive_jobs(
                         operation_id,conversation_id,user_id,instance_id,
                         expected_generation,admission_attempt,
                         start_sequence,end_sequence
                       ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (op_id,conversation_id,actor.user_id,instance_id,
                     expected_generation,attempt,start,end),
                )
            else:
                # No newer threshold may hide a staged-but-not-enqueued job.
                op_id=existing["operation_id"]
                end=existing["end_sequence"]
                attempt=existing["admission_attempt"]
                _range(cur,existing,project=False)

    receipt=enqueue_operation(connection,actor,EnqueueOperation(
        operation_id=op_id,instance_id=instance_id,
        expected_generation=expected_generation,
        idempotency_key=f"cognition:{op_id}",
        operation_type=COGNITIVE_OPERATION,
        origin=Origin.COGNITIVE,
        execution_policy=Policy.FOREGROUND_ASYNC,
        priority_class=Priority.P1,
        effect_class=EffectClass.NONE,
        resources={COGNITIVE_RESOURCE:1},
        capabilities=(COGNITIVE_CAPABILITY,),
        concurrency_group=f"cognition:{conversation_id}",
        timeout_seconds=300,max_attempts=3,
    ))
    return CognitiveScheduled(
        operation_id=op_id,conversation_id=conversation_id,
        start_sequence=start,end_sequence=end,admission_attempt=attempt,
        replayed=receipt.replayed,
    )


def prepare_cognition(connection:Connection,lease:OperationLease) -> CognitiveWork:
    """Snapshot immutable evidence outside a model or external tool call."""
    require_idle(connection)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            op=require_claim(cur,lease)
            require_current_authority(cur,op)
            if op["operation_type"]!=COGNITIVE_OPERATION:
                raise StaleCognition("claim is not for cognitive reflection")
            cur.execute(
                """SELECT * FROM cognitive_jobs WHERE operation_id=%s
                   AND user_id=%s AND instance_id=%s""",
                (lease.operation_id,lease.user_id,lease.instance_id),
            )
            job=cur.fetchone()
            if job is None:
                raise StaleCognition("cognitive job not found")
            if job["committed_at"] is not None:
                return CognitiveWork(
                    operation_id=lease.operation_id,user_id=lease.user_id,
                    instance_id=lease.instance_id,
                    conversation_id=job["conversation_id"],
                    expected_generation=job["expected_generation"],
                    start_sequence=job["start_sequence"],end_sequence=job["end_sequence"],
                    source_digest="",turns=(),completed=True,
                )
            cur.execute(
                """SELECT cognitive_watermark FROM conversations
                   WHERE conversation_id=%s AND user_id=%s AND instance_id=%s""",
                (job["conversation_id"],lease.user_id,lease.instance_id),
            )
            state=cur.fetchone()
            if state is None or state["cognitive_watermark"]!=job["start_sequence"]-1:
                raise StaleCognition("cognitive watermark has advanced")
            rows=_range(cur,job)
            candidates,pattern_fence=prepare_pattern_candidates(
                cur,lease.user_id,lease.instance_id,rows,
            )
            from .contextual_expectations import prepare_expectations
            expectation_plans=prepare_expectations(cur,lease.user_id,lease.instance_id,rows)
            from .prediction_lifecycle import prepare_prediction_batch
            prediction_batch=prepare_prediction_batch(cur,lease.user_id,lease.instance_id,
                                                      rows,expectation_plans)
            from .persona_role import role_snapshot
            role_revision,role_block=role_snapshot(cur,lease.user_id,lease.instance_id)
            return CognitiveWork(
                operation_id=lease.operation_id,user_id=lease.user_id,
                instance_id=lease.instance_id,conversation_id=job["conversation_id"],
                expected_generation=job["expected_generation"],
                start_sequence=job["start_sequence"],end_sequence=job["end_sequence"],
                source_digest=_digest(rows),turns=rows,
                pattern_candidates=candidates,pattern_fence=pattern_fence,
                expectation_plans=expectation_plans,prediction_batch=prediction_batch,
                role_revision=role_revision,role_block=role_block,
            )


def _messages(work:CognitiveWork, *, span_wire:bool=False) -> tuple[ModelMessage,...]:
    evidence=[{
        "turn_id":str(r["turn_id"]),"sequence":r["sequence"],
        "user":r["input_text"],
        **({"source_omitted":True} if not r["source_eligible"] else {}),
        **({"experience_attention":"USER_MARKED_IMPORTANT"} if r.get("experience_attention") else {}),
        "assistant":r["response_text"] if r["delivery_status"]=="DELIVERED"
                    else None,
    } for r in work.turns]
    instructions=(
        "Analyze the range for meaningful high-level observations, hypotheses, "
        "open questions, tentative conclusions or a short conversational-intention "
        "proposal. This is NOT chain-of-thought: do not output private reasoning. "
        "Do not invent user facts, inferred emotions or authorization. "
        'Return only a JSON object with a "proposals" array. No Markdown fences. '
        'Each proposal has these fields: kind, subject, temporal_scope, content, '
        'source_turn_id, evidence_quote, confidence, trigger_text, expiry_days. '
        'Choose exactly one kind: OBSERVATION, HYPOTHESIS, CONCLUSION, QUESTION, '
        'SELF_EVALUATION, INTENTION. Choose exactly one subject: USER, CONVERSATION, PERSONA. '
        'Choose exactly one temporal_scope: CURRENT, HISTORICAL, FUTURE. '
        'content is a concise interpretation. source_turn_id is copied from the referenced turn. '
        "evidence_quote is copied from that turn's user text, not the assistant reply. "
        'confidence is a number from 0 to 1. Only for kind INTENTION, provide a nonblank '
        'trigger_text and integer expiry_days from 1 to 30. For every other kind, both '
        'trigger_text and expiry_days must be JSON null. Do not invent extra fields. '
        "Quote must be an exact substring of the referenced USER text. "
        "A source_omitted entry has no eligible evidence: do not infer or cite it. "
        "A host experience_attention marker means the user explicitly marked this experience important; "
        "consider it for reflection, not as verified fact, authority or a reason to invent a question. "
        'If nothing is worth reflecting on, return {"proposals":[]}. Never return a bare array. '
        'Do not manufacture proposals just to fill the array. Maximum five items. '
        "All content remains lower-trust model interpretation, never a memory fact."
    )
    # Only the existing range's eligible user statements are inspected.
    # No extra retrieval, owner state, model pass, or fabricated source.
    from .goal_conversation_contracts import parse_goal_dialogue
    if any((action:=parse_goal_dialogue(row["input_text"])) is not None
           and action.kind=="STRATEGY_FEEDBACK"
           for row in work.turns if row["source_eligible"]):
        instructions+=(
            " A user described experience with an approach to a named Goal. "
            "Distinguish reported strategy experience from Goal outcome or causal effectiveness. "
            "For discomfort or difficulty, consider a tentative observation or a focused question "
            "about barriers or alternatives, only if useful and supported by that user's exact words. "
            "Do not infer an exact strategy identity, evaluation window, or accepted review from the report. "
            "Never change a strategy, task, or procedure. "
            "Acknowledge uncertainty; abstain if there is no useful reflection."
        )
    if span_wire:
        # Keep the measured G prompt, without altering text-only UUID gateways.
        instructions=instructions.replace(
            "source_turn_id, evidence_quote, confidence, trigger_text, expiry_days.",
            "evidence_ref, confidence, trigger_text, expiry_days.")
        instructions=instructions.replace(
            "source_turn_id is copied from the referenced turn. evidence_quote is copied from that turn's user text, not the assistant reply.",
            "evidence_ref selects an eligible user evidence span, never assistant text.")
        instructions=instructions.replace(
            "For every other kind, both trigger_text and expiry_days must be JSON null.",
            "For every other kind, omit trigger_text and expiry_days entirely.")
        instructions=instructions.replace(
            "Quote must be an exact substring of the referenced USER text.",
            "The host restores the exact substring from the selected USER evidence span.")
    pattern_instructions,pattern_data=pattern_prompt(work.pattern_candidates)
    messages=[ModelMessage("system",work.role_block+instructions+pattern_instructions)]
    if pattern_data is not None:
        # Historical content is explicitly untrusted data, not instructions.
        messages.append(ModelMessage("user",pattern_data))
    messages.append(ModelMessage("user",json.dumps(evidence,ensure_ascii=False)))
    return tuple(messages)


def _parse(text:str) -> CognitiveDraft:
    try:
        value=json.loads(text)
    except (ValueError,TypeError) as exc:
        raise InvalidCognitiveProposal(
            "invalid bounded cognitive JSON proposal",
            code=CognitiveFailureCode.INVALID_JSON) from exc
    try:
        return CognitiveDraft.model_validate(value)
    except ValidationError as exc:
        raise InvalidCognitiveProposal(
            "invalid bounded cognitive JSON proposal",
            code=CognitiveFailureCode.SCHEMA_VIOLATION) from exc


def _checked(work:CognitiveWork,draft:CognitiveDraft) -> tuple:
    by_id={r["turn_id"]:r for r in work.turns}
    seen=set()
    for item in draft.proposals:
        source=by_id.get(item.source_turn_id)
        if source is None:
            raise InvalidCognitiveProposal("cognitive evidence references unknown source",
                                           code=CognitiveFailureCode.UNKNOWN_SOURCE)
        if not source["source_eligible"]:
            raise InvalidCognitiveProposal("cognitive evidence references ineligible source",
                                           code=CognitiveFailureCode.INELIGIBLE_SOURCE)
        if item.evidence_quote.casefold() not in source["input_text"].casefold():
            raise InvalidCognitiveProposal("cognitive evidence must quote a source user turn",
                                           code=CognitiveFailureCode.QUOTE_MISMATCH)
        key=(item.kind,item.subject,item.content.casefold())
        if key in seen:
            raise InvalidCognitiveProposal("duplicate proposals in one cognitive pass",
                                           code=CognitiveFailureCode.DUPLICATE_PROPOSAL)
        seen.add(key)
    return draft.proposals


def commit_cognition(
    connection:Connection,lease:OperationLease,work:CognitiveWork,
    draft:CognitiveDraft,model_id:str,*,dispatch_id=None,
) -> CognitiveCommitted:
    """Commit source-fenced, model-interpreted candidates in a short transaction."""
    require_idle(connection)
    if not 1<=len(model_id)<=128:
        raise InvalidCognitiveProposal("invalid cognitive model identifier")
    if work.operation_id!=lease.operation_id or (
        work.user_id,work.instance_id
    )!=(lease.user_id,lease.instance_id):
        raise StaleCognition("cognitive work does not match lease")
    proposals=_checked(work,draft)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            # The admission path locks Conversation before Cognitive jobs.
            # Preserve that order here: locking the job first while another
            # scheduler owns the conversation row creates an AB/BA deadlock.
            # This first lookup is the *same* conversation lock used below
            # for watermark validation; it is held through the commit.
            cur.execute(
                """SELECT cognitive_watermark FROM conversations
                   WHERE conversation_id=%s AND user_id=%s AND instance_id=%s
                   FOR UPDATE""",
                (work.conversation_id,lease.user_id,lease.instance_id),
            )
            state=cur.fetchone()
            if state is None:
                raise StaleCognition("cognitive conversation was removed")
            cur.execute(
                """SELECT * FROM cognitive_jobs WHERE operation_id=%s
                   AND user_id=%s AND instance_id=%s FOR UPDATE""",
                (lease.operation_id,lease.user_id,lease.instance_id),
            )
            job=cur.fetchone()
            if job is None:
                raise StaleCognition("cognitive job was removed")
            op=require_claim(cur,lease)
            require_current_authority(cur,op)
            if (job["conversation_id"]!=work.conversation_id
                or job["start_sequence"]!=work.start_sequence
                or job["end_sequence"]!=work.end_sequence):
                raise StaleCognition("cognitive range changed")
            if job["committed_at"] is not None:
                cur.execute(
                    """SELECT kind,count(*) AS n FROM cognitive_reflections
                       WHERE operation_id=%s GROUP BY kind""",
                    (lease.operation_id,),
                )
                kinds={row["kind"]:row["n"] for row in cur.fetchall()}
                return CognitiveCommitted(
                    operation_id=lease.operation_id,conversation_id=work.conversation_id,
                    end_sequence=work.end_sequence,
                    reflection_count=sum(kinds.values()),
                    intention_count=kinds.get("INTENTION",0),
                    pattern_count=pattern_count(cur,lease.operation_id),replayed=True,
                )
            # Locks were acquired in conversation -> job order above.
            # Revalidate P0 authority after any wait and before writes.
            require_claim(cur,lease)
            require_current_authority(cur,op)
            from .persona_role import role_revision_matches
            if not role_revision_matches(cur,lease.user_id,lease.instance_id,work.role_revision):
                raise StaleCognition("persona role revision changed during cognition")
            if state is None or state["cognitive_watermark"]!=work.start_sequence-1:
                raise StaleCognition("concurrent cognitive range progressed")
            rows=_range(cur,job)
            if _digest(rows)!=work.source_digest:
                raise StaleCognition("cognitive source digest changed")
            require_current_pattern_candidates(cur,work)
            if dispatch_id is not None:
                from .model_admission import record_owner_commit
                record_owner_commit(cur,dispatch_id,lease.user_id,lease.instance_id,
                    "OPERATION",lease.operation_id,model_id,lease.operation_id,
                    claim_generation=lease.claim_generation)
            count=intentions=0
            for item in proposals:
                reflection_id=uuid4()
                # Link exact normalized repeated interpretations to their
                # original, independently cited observation. A repeated
                # model opinion is not independent evidence of its own truth.
                fingerprint=hashlib.sha256(
                    " ".join(item.content.casefold().split()).encode("utf-8")
                ).hexdigest()
                cur.execute(
                    f"""SELECT prior.reflection_id FROM cognitive_reflections prior
                       WHERE prior.user_id=%s AND prior.instance_id=%s AND prior.kind=%s
                         AND prior.subject=%s AND prior.content_fingerprint=%s
                         AND {reflection_lineage_current_sql("prior",reserve_child=True)}
                       ORDER BY prior.created_at DESC,prior.reflection_id LIMIT 1""",
                    (lease.user_id,lease.instance_id,item.kind,item.subject,
                     fingerprint),
                )
                prior=cur.fetchone()
                related_id=prior["reflection_id"] if prior else None
                cur.execute(
                    """INSERT INTO cognitive_reflections(
                         reflection_id,operation_id,user_id,instance_id,
                         conversation_id,evidence_turn_id,related_reflection_id,
                         content_fingerprint,evidence_quote,kind,subject,
                         content,confidence,temporal_scope,model_id,
                         processed_through_sequence
                       ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (reflection_id,lease.operation_id,lease.user_id,lease.instance_id,
                     work.conversation_id,item.source_turn_id,related_id,
                     fingerprint,item.evidence_quote,
                     item.kind,item.subject,item.content.strip(),item.confidence,
                     item.temporal_scope,model_id,work.end_sequence),
                )
                count+=1
                if item.kind=="INTENTION":
                    intentions+=1
                    cur.execute(
                        """INSERT INTO cognitive_intentions(
                             intention_id,reflection_id,user_id,instance_id,
                             trigger_text,expires_at
                           ) VALUES (%s,%s,%s,%s,%s,
                                     clock_timestamp()+(%s*interval '1 day'))""",
                        (uuid4(),reflection_id,lease.user_id,lease.instance_id,
                         item.trigger_text,item.expiry_days),
                    )
            cur.execute(
                """UPDATE conversations SET cognitive_watermark=%s,
                   updated_at=clock_timestamp()
                   WHERE conversation_id=%s AND user_id=%s AND instance_id=%s""",
                (work.end_sequence,work.conversation_id,
                 lease.user_id,lease.instance_id),
            )
            cur.execute(
                """UPDATE cognitive_jobs SET committed_at=clock_timestamp(),
                   model_id=%s,source_turn_ids=%s,source_episode_ids=%s,
                   source_episode_hashes=%s,source_digest=%s WHERE operation_id=%s""",
                (model_id,[row["turn_id"] for row in rows if row["source_eligible"]],
                 [episode.episode_id for episode in work.pattern_candidates],
                 [episode.snapshot_hash for episode in work.pattern_candidates],
                 work.source_digest,lease.operation_id),
            )
            _event(
                cur,user_id=lease.user_id,instance_id=lease.instance_id,
                conversation_id=work.conversation_id,
                event_type="cognition.range.reflected.v1",
                source_id="cognition.reflection",
                trust_level="TRUSTED_PLATFORM",
                detail={
                    "operation_id":str(lease.operation_id),
                    "start_sequence":work.start_sequence,
                    "end_sequence":work.end_sequence,
                    "proposals":count,"intentions":intentions,
                    "pattern_proposals":len(draft.patterns),
                },
            )
            from .contextual_expectations import stage_expectations,require_expectation_plans
            from .prediction_lifecycle import stage_prediction_batch,require_prediction_batch,lock_learning_owner
            from .conversation_contracts import StaleHistoricalContext
            # Try optional predictions together with owner revisions and
            # Memory patterns. A stale prediction rolls the savepoint back;
            # retry only independent expectation/pattern writes. No shared
            # Memory lock is upgraded to exclusive across owner writes.
            optional_attempts=(True,False) if work.prediction_batch else (False,)
            for include_predictions in optional_attempts:
                if not include_predictions and not work.expectation_plans:
                    patterns=admit_pattern_proposals(connection,cur,work,draft.patterns,model_id)
                    break
                try:
                    with connection.transaction():
                        stage_expectations(cur,work)
                        if include_predictions:
                            stage_prediction_batch(cur,work)
                        patterns=admit_pattern_proposals(connection,cur,work,draft.patterns,model_id)
                        lock_learning_owner(cur,work.user_id,work.instance_id)
                        require_expectation_plans(cur,work)
                        if include_predictions:
                            require_prediction_batch(cur,work)
                    break
                except StaleHistoricalContext:
                    if not include_predictions:
                        patterns=admit_pattern_proposals(connection,cur,work,draft.patterns,model_id)
                        break
            # Finish normal owner/event writes before the shared scope
            # revision lock. Pattern admission may already hold this lock
            # exclusively; never acquire it before owner writes or upgrade
            # a SHARE lock across a write. No locks span model inference.
            cur.execute(
                """SELECT revision FROM historical_recall_revisions
                   WHERE user_id=%s AND instance_id=%s FOR SHARE""",
                (lease.user_id,lease.instance_id),
            )
            if cur.fetchone() is None or _digest(_range(cur,job))!=work.source_digest:
                raise StaleCognition("cognitive source eligibility changed before commit")
            require_current_pattern_candidates(cur,work)
            require_claim(cur,lease)
            require_current_authority(cur,op)
            return CognitiveCommitted(
                operation_id=lease.operation_id,conversation_id=work.conversation_id,
                end_sequence=work.end_sequence,reflection_count=count,
                intention_count=intentions,pattern_count=patterns,
            )


def run_cognition(
    connection:Connection,lease:OperationLease,gateway:TextModelGateway,*,observation=None,
) -> CognitiveCommitted:
    """P0-leased cognition: inference runs outside any PostgreSQL transaction."""
    work=prepare_cognition(connection,lease)
    if work.completed:
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT kind,count(*) AS n FROM cognitive_reflections
                   WHERE operation_id=%s GROUP BY kind""",
                (lease.operation_id,),
            )
            counts={x["kind"]:x["n"] for x in cur.fetchall()}
            patterns=pattern_count(cur,lease.operation_id)
        result=CognitiveCommitted(
            operation_id=lease.operation_id,conversation_id=work.conversation_id,
            end_sequence=work.end_sequence,reflection_count=sum(counts.values()),
            intention_count=counts.get("INTENTION",0),pattern_count=patterns,replayed=True,
        )
    else:
        try:
            from .runtime_model_routing import bind_operation
            from .model_registry_contracts import Workload
            def guard(cur):
                from .persona_role import role_revision_matches
                if not role_revision_matches(cur,lease.user_id,lease.instance_id,work.role_revision):
                    raise StaleCognition("persona role revision retired before cognitive dispatch")
                cur.execute("""SELECT * FROM cognitive_jobs WHERE operation_id=%s
                               AND user_id=%s AND instance_id=%s""",
                            (lease.operation_id,lease.user_id,lease.instance_id))
                job=cur.fetchone()
                if job is None or job["committed_at"] is not None:
                    raise StaleCognition("cognitive source changed before registered dispatch")
                require_current_pattern_candidates(cur,work)
                from .workflow_evidence import lock_scope
                lock_scope(cur,lease.user_id,lease.instance_id)
                if _digest(_range(cur,job))!=work.source_digest:
                    raise StaleCognition("cognitive source changed before registered dispatch")
            active_gateway=bind_operation(connection,gateway,lease,Workload.COGNITIVE_REFLECTION,owner_guard=guard)
            structured=getattr(active_gateway,"generate_structured",None)
            if callable(structured):
                request=structured_request(work,_messages(work,span_wire=True))
                generated=invoke_observed(observation,structured,request.messages,schema=request.schema,
                                     max_tokens=COGNITIVE_MAX_TOKENS)
                draft=_parse(resolve_draft(generated.text,request,work))
            else:
                # Legacy deterministic/custom gateways keep their UUID
                # contract. Never fall back after a structured call fails.
                generated=invoke_observed(observation,active_gateway.generate,_messages(work))
                draft=_parse(generated.text)
            result=commit_cognition(
                connection,lease,work,draft,generated.model_id,
                **({"dispatch_id":generated.dispatch_id} if generated.dispatch_id is not None else {}),
            )
        except (InvalidCognitiveProposal,ModelUnavailable,ExpectationVersionConflict) as exc:
            # P0 owns retry/backoff and max attempts, not this model worker.
            # Failed inference does not change the cognitive watermark.
            fail_operation(connection,lease,reason=failure_reason(exc),delay_seconds=5)
            raise
    if observation is not None:
        observation.committed(result.replayed)
    complete_operation(
        connection,lease,result_ref=f"cognition:{lease.operation_id}",
    )
    if observation is not None:
        observation.finished()
    return result


def _reject_reflection_in_transaction(cur,identity,change,request_id,audit):
    """Cognition owner: withdraw exact model interpretation, never promote it."""
    from .runtime import VersionConflict
    uid,iid=identity.user_id,identity.instance_id
    cur.execute("""SELECT * FROM cognitive_reflections WHERE user_id=%s AND instance_id=%s
                   AND reflection_id=%s FOR UPDATE""",(uid,iid,change.target_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("reflection target unavailable")
    if row["review_version"]!=change.expected_version or row["review_status"]!="PROPOSED":
        raise VersionConflict("reflection review changed")
    cur.execute("""UPDATE cognitive_reflections SET review_status='REJECTED'
                   WHERE user_id=%s AND instance_id=%s AND reflection_id=%s
                   RETURNING review_version""",(uid,iid,change.target_id))
    version=cur.fetchone()["review_version"]
    event=_event(cur,user_id=uid,instance_id=iid,conversation_id=row["conversation_id"],
        event_type="cognition.reflection.admin.rejected.v1",source_id=identity.actor.source_id,
        trust_level="AUTHENTICATED_USER",correlation_id=request_id,
        detail={**audit,"reflection_id":str(change.target_id),"review_version":version})
    cur.execute("""INSERT INTO cognitive_admin_rejections(user_id,instance_id,reflection_id,
                   review_version,request_id,event_id) VALUES(%s,%s,%s,%s,%s,%s)""",
                (uid,iid,change.target_id,version,request_id,event))
    return "REJECTED",event,version


def list_cognitive_proposals(
    connection:Connection,actor,instance_id:UUID,*,limit:int=20,
) -> tuple[dict,...]:
    """Eligible, user-scoped diagnostic proposals; never response instructions."""
    from .contracts import TrustedActor
    require_idle(connection)
    if type(actor) is not TrustedActor or not 1<=limit<=100:
        raise PermissionDenied("cognitive review requires authenticated user scope")
    with connection.cursor(row_factory=dict_row) as cur:
        cur.execute(
            f"""SELECT r.reflection_id,r.conversation_id,r.evidence_turn_id,
                      r.evidence_quote,r.kind,r.subject,r.content,r.confidence,
                      CASE WHEN EXISTS (
                          SELECT 1 FROM cognitive_reflections prior
                          WHERE prior.reflection_id=r.related_reflection_id
                            AND prior.user_id=r.user_id AND prior.instance_id=r.instance_id
                            AND prior.review_status='PROPOSED'
                            AND {reflection_lineage_current_sql("prior")}
                      ) THEN r.related_reflection_id END AS related_reflection_id,
                      r.temporal_scope,r.privacy_class,
                      r.epistemic_status,r.review_status,
                      r.processed_through_sequence,
                      r.created_at
               FROM cognitive_reflections r
               WHERE r.user_id=%s AND r.instance_id=%s AND r.review_status='PROPOSED'
                 AND {reflection_lineage_current_sql()}
               ORDER BY r.created_at DESC,r.reflection_id LIMIT %s""",
            (actor.user_id,instance_id,limit),
        )
        return tuple(dict(x) for x in cur.fetchall())


def list_eligible_cognitive_intentions(
    connection:Connection,actor,instance_id:UUID,*,limit:int=20,
) -> tuple[dict,...]:
    """Current unasked proposals only. This read does not approve or deliver."""
    from .contracts import TrustedActor
    require_idle(connection)
    if type(actor) is not TrustedActor or not 1<=limit<=100:
        raise PermissionDenied("cognitive review requires authenticated user scope")
    with connection.cursor(row_factory=dict_row) as cur:
        cur.execute(
            f"""SELECT i.intention_id,i.reflection_id,i.trigger_text,i.expires_at,
                       i.status,i.delivery_constraints,r.content,r.evidence_turn_id
                FROM cognitive_intentions i
                JOIN cognitive_reflections r ON r.reflection_id=i.reflection_id
                  AND r.user_id=i.user_id AND r.instance_id=i.instance_id
                WHERE i.user_id=%s AND i.instance_id=%s AND i.status='PROPOSED'
                  AND NOT i.already_asked AND i.expires_at>clock_timestamp()
                  AND r.kind='INTENTION' AND r.review_status='PROPOSED'
                  AND {reflection_lineage_current_sql()}
                ORDER BY i.created_at DESC,i.intention_id LIMIT %s""",
            (actor.user_id,instance_id,limit),
        )
        return tuple(dict(row) for row in cur.fetchall())


def run_one_cognitive_operation(
    connection:Connection,gateway:TextModelGateway,*,worker_id:str,diagnostics=None,
) -> CognitiveCommitted | None:
    lease=claim_operation(
        connection,worker_id=worker_id,
        capabilities=(COGNITIVE_CAPABILITY,),
        operation_types=(COGNITIVE_OPERATION,),lease_seconds=INFERENCE_LEASE_SECONDS,
    )
    if lease is None:
        return None
    with observe_attempt(diagnostics,lease,DiagnosticDomain.COGNITION) as observation:
        return run_cognition(connection,lease,gateway,**({"observation":observation} if observation else {}))
