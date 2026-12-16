"""Explicit trusted off-path collection of short-lived diagnostic metadata.

Producers still emit only into their bounded local buffer. A host maintenance
caller transfers a bounded batch for one authorized scope on an idle
connection, outside conversation and owner transactions. This module does
not create threads, poll the database, schedule persona work or accept
client-supplied diagnostic records. Local collection is opt-in. No raw text,
credential, exception, prompt or model reasoning fields can enter the sink.
"""
from dataclasses import dataclass
from uuid import UUID

from psycopg.rows import dict_row

from .diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticEvent,
    DiagnosticOutcome,DiagnosticPage,DiagnosticReason,DiagnosticRecord,DiagnosticRoute,Severity,
    ContextCategory,ProcessingDecision,RetrievalSource,
)
from .inspection import InspectionAction,_authorized_read,_issuer
from .operation_contracts import require_idle
from .runtime import PermissionDenied


SCOPE_CAPACITY=1024


@dataclass(frozen=True,slots=True)
class CollectionResult:
    offered: int
    inserted: int
    skipped: int  # duplicate, expired or out-of-bound timestamp
    expired_removed: int
    capacity_removed: int


def collect_diagnostics(connection,actor,instance_id,buffer,*,limit=100):
    """Transfer oldest pending records, remove them locally only after commit.

    A retry before local acknowledgement is idempotent while the record is
    retained. A failed transfer leaves the bounded local batch available
    subject to normal TTL/eviction. Concurrent producers may drop records
    rather than wait on a collector snapshot; no database lock during emit.
    """
    require_idle(connection)
    _issuer(actor)
    if type(buffer) is not DiagnosticBuffer:
        raise ValueError("invalid diagnostic buffer")
    batch=buffer._collection_batch(actor.user_id,instance_id,limit)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET LOCAL lock_timeout='2s'")
            cur.execute("SET LOCAL statement_timeout='5s'")
            cur.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
                        (actor.user_id,instance_id))
            if cur.fetchone() is None:
                raise PermissionDenied("diagnostic collection scope unavailable")
            if not batch:
                return CollectionResult(0,0,0,0,0)
            cur.execute(
                """INSERT INTO diagnostic_collection_scopes(user_id,instance_id)
                   VALUES (%s,%s) ON CONFLICT DO NOTHING""",
                (actor.user_id,instance_id))
            cur.execute(
                """SELECT last_sequence FROM diagnostic_collection_scopes
                   WHERE user_id=%s AND instance_id=%s FOR UPDATE""",
                (actor.user_id,instance_id))
            sequence=cur.fetchone()["last_sequence"]
            cur.execute(
                """DELETE FROM collected_diagnostics WHERE user_id=%s AND instance_id=%s
                   AND expires_at<=clock_timestamp()""",(actor.user_id,instance_id))
            expired=cur.rowcount
            inserted=0
            for record,expires in batch:
                e=record.event
                cur.execute(
                    """INSERT INTO collected_diagnostics(
                        record_id,user_id,instance_id,trace_id,recorded_at,expires_at,
                        severity,domain,code,outcome,reason,turn_id,response_id,
                        event_id,operation_id,profile_id,profile_revision,collection_sequence,
                        route,duration_ms,message_count,context_chars,
                        context_category,processing_decision,source_type,source_id,candidate_rank,candidate_score_millionths,budget_chars,attempt)
                       SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
                       WHERE %s::timestamptz>clock_timestamp()
                         AND %s::timestamptz<=clock_timestamp()+interval '5 seconds'
                       ON CONFLICT(record_id) DO NOTHING""",
                    (record.record_id,e.user_id,e.instance_id,e.trace_id,
                     record.recorded_at,expires,e.severity.value,e.domain.value,e.code.value,
                     e.outcome.value,e.reason.value,e.turn_id,e.response_id,e.event_id,
                     e.operation_id,e.profile_id,e.profile_revision,sequence+1,
                     e.route.value if e.route is not None else None,e.duration_ms,e.message_count,e.context_chars,
                     e.context_category.value if e.context_category else None,
                     e.processing_decision.value if e.processing_decision else None,
                     e.source_type.value if e.source_type else None,e.source_id,e.candidate_rank,
                     e.candidate_score_millionths,e.budget_chars,e.attempt,
                     expires,record.recorded_at))
                inserted+=cur.rowcount
                sequence+=cur.rowcount
            cur.execute(
                """UPDATE diagnostic_collection_scopes SET last_sequence=%s
                   WHERE user_id=%s AND instance_id=%s""",
                (sequence,actor.user_id,instance_id))
            # One scope lock serializes the cap across independent producers.
            # Normal bounded work: at most SCOPE_CAPACITY + limit rows present.
            cur.execute(
                """DELETE FROM collected_diagnostics d USING (
                      SELECT record_id FROM collected_diagnostics
                      WHERE user_id=%s AND instance_id=%s
                      ORDER BY recorded_at DESC,record_id DESC OFFSET %s
                   ) surplus WHERE d.record_id=surplus.record_id
                     AND d.user_id=%s AND d.instance_id=%s""",
                (actor.user_id,instance_id,SCOPE_CAPACITY,actor.user_id,instance_id))
            evicted=cur.rowcount
    buffer._acknowledge_collection(record.record_id for record,_ in batch)
    return CollectionResult(len(batch),inserted,len(batch)-inserted,expired,evicted)


def inspect_collected_diagnostics(connection,token,instance_id,*,limit=100,
                                  minimum_level=Severity.TRACE,domain=None,trace_id=None):
    """Same authenticated, audited boundary as local buffer inspection."""
    if (type(limit) is not int or not 1<=limit<=200
        or type(minimum_level) is not Severity
        or (domain is not None and type(domain) is not DiagnosticDomain)
        or (trace_id is not None and type(trace_id) is not UUID)):
        raise ValueError("invalid diagnostic filter")

    def query(cur,identity):
        cur.execute(
            """SELECT record_id,user_id,instance_id,trace_id,recorded_at,severity,
                      domain,code,outcome,reason,turn_id,response_id,event_id,
                      operation_id,profile_id,profile_revision,route,duration_ms,message_count,context_chars,
                      context_category,processing_decision,source_type,source_id,candidate_rank,candidate_score_millionths,budget_chars,attempt
               FROM collected_diagnostics
               WHERE user_id=%s AND instance_id=%s AND expires_at>clock_timestamp()
                 AND severity>=%s AND (%s::text IS NULL OR domain=%s)
                 AND (%s::uuid IS NULL OR trace_id=%s)
               ORDER BY recorded_at DESC,record_id DESC LIMIT %s""",
            (identity.user_id,identity.instance_id,minimum_level.value,
             domain.value if domain is not None else None,
             domain.value if domain is not None else None,trace_id,trace_id,limit+1))
        rows=cur.fetchall()
        records=[]
        for r in rows[:limit]:
            event=DiagnosticEvent(
                user_id=r["user_id"],instance_id=r["instance_id"],trace_id=r["trace_id"],
                severity=Severity(r["severity"]),domain=DiagnosticDomain(r["domain"]),
                code=DiagnosticCode(r["code"]),outcome=DiagnosticOutcome(r["outcome"]),
                reason=DiagnosticReason(r["reason"]),turn_id=r["turn_id"],
                response_id=r["response_id"],event_id=r["event_id"],operation_id=r["operation_id"],
                profile_id=r["profile_id"],profile_revision=r["profile_revision"],
                route=DiagnosticRoute(r["route"]) if r["route"] else None,
                duration_ms=r["duration_ms"],message_count=r["message_count"],context_chars=r["context_chars"],
                context_category=ContextCategory(r["context_category"]) if r["context_category"] else None,
                processing_decision=ProcessingDecision(r["processing_decision"]) if r["processing_decision"] else None,
                source_type=RetrievalSource(r["source_type"]) if r["source_type"] else None,
                source_id=r["source_id"],candidate_rank=r["candidate_rank"],
                candidate_score_millionths=r["candidate_score_millionths"],budget_chars=r["budget_chars"],attempt=r["attempt"])
            records.append(DiagnosticRecord(r["record_id"],r["recorded_at"],event))
        return DiagnosticPage(tuple(records),len(rows)>limit)

    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def prune_collected_diagnostics(connection,actor,*,limit=1000):
    """Bounded user-scoped physical expiry; expired rows are never readable.

    Deployment invokes this maintenance outside foreground work, including
    for quiet scopes. No purge of authoritative events or other owner state.
    """
    require_idle(connection)
    _issuer(actor)
    if type(limit) is not int or not 1<=limit<=1000:
        raise ValueError("invalid diagnostic prune limit")
    with connection.transaction():
        result=connection.execute(
            """WITH expired AS (
                   SELECT record_id FROM collected_diagnostics WHERE user_id=%s
                     AND expires_at<=clock_timestamp()
                   ORDER BY expires_at,record_id LIMIT %s FOR UPDATE SKIP LOCKED
               ) DELETE FROM collected_diagnostics d USING expired e
                   WHERE d.record_id=e.record_id AND d.user_id=%s""",
            (actor.user_id,limit,actor.user_id))
        return result.rowcount


@dataclass(frozen=True,slots=True)
class DiagnosticTailPage:
    records: tuple[dict,...]
    next_after: int
    high_watermark: int
    has_more: bool
    unavailable_collected: int
    filtered: int


def tail_collected_diagnostics(connection,token,instance_id,*,after=0,limit=100,
                              minimum_level=Severity.TRACE,domain=None,trace_id=None,
                              since=None,live_bound_consent=False,turn_id=None,operation_id=None):
    """Scan collected records in scoped commit order, not producer timestamps.

    Filters apply after the bounded scan, so a filter cannot hide a cursor
    gap or cause a repeated page. Late-collected older timestamps are seen
    on a later cursor. Missing sequence positions represent already-collected
    metadata unavailable due to TTL/eviction, not all producer-side losses.
    No unbounded count or cross-scope activity leaks.
    """
    from datetime import datetime
    if (type(live_bound_consent) is not bool
        or type(after) is not int or not 0<=after<=2**63-1
        or type(limit) is not int or not 1<=limit<=200
        or type(minimum_level) is not Severity
        or (domain is not None and type(domain) is not DiagnosticDomain)
        or (trace_id is not None and type(trace_id) is not UUID)
        or (turn_id is not None and type(turn_id) is not UUID)
        or (operation_id is not None and type(operation_id) is not UUID)
        or (since is not None and (type(since) is not datetime or since.tzinfo is None
                                  or since.utcoffset() is None))):
        raise ValueError("invalid diagnostic tail cursor/filter")

    def query(cur,identity):
        scope=(identity.user_id,identity.instance_id)
        cur.execute(
            """SELECT last_sequence FROM diagnostic_collection_scopes
               WHERE user_id=%s AND instance_id=%s""",scope)
        head=cur.fetchone()
        high=head["last_sequence"] if head else 0
        if after>high:
            raise ValueError("tail cursor exceeds scope watermark; reset explicitly")
        cur.execute(
            """SELECT collection_sequence,record_id,trace_id,recorded_at,severity,
                      domain,code,outcome,reason,turn_id,response_id,event_id,
                      operation_id,profile_id,profile_revision,route,duration_ms,message_count,context_chars,
                      context_category,processing_decision,source_type,source_id,candidate_rank,candidate_score_millionths,budget_chars,attempt
               FROM collected_diagnostics WHERE user_id=%s AND instance_id=%s
                 AND collection_sequence>%s AND collection_sequence<=%s
                 AND expires_at>clock_timestamp()
               ORDER BY collection_sequence LIMIT %s""",(*scope,after,high,limit+1))
        rows=cur.fetchall()
        scanned=rows[:limit]
        more=len(rows)>limit
        end=scanned[-1]["collection_sequence"] if more else high
        # Snapshot high first, then bound the query by high: a later insert
        # cannot appear as a gap. Concurrent retention removal is a real loss.
        unavailable=end-after-len(scanned)
        records=tuple(dict(r) for r in scanned
            if r["severity"]>=minimum_level.value
            and (domain is None or r["domain"]==domain.value)
            and (trace_id is None or r["trace_id"]==trace_id)
            and (since is None or r["recorded_at"]>=since)
            and (turn_id is None or r["turn_id"]==turn_id)
            and (operation_id is None or r["operation_id"]==operation_id))
        return DiagnosticTailPage(records,end,high,more,unavailable,len(scanned)-len(records))

    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query,
                            live_bound_consent=live_bound_consent)
