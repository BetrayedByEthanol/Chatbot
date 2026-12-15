"""Bounded process-local metadata telemetry; no IO, prompt or free-text sink.

Diagnostic records are NOT durable events, audit receipts or cognitive state.
Trusted host call sites supply correlation IDs; never deserialize a diagnostic
event from client/model/tool payloads. Scope checks on external reads belong to
inspection.py. The buffer is deliberately injectable, not a global singleton.
"""
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import IntEnum, StrEnum
from threading import Lock
from time import monotonic
from uuid import UUID, uuid4


class Severity(IntEnum):
    TRACE = 5
    DEBUG = 10
    INFO = 20
    WARNING = 30
    ERROR = 40


class DiagnosticDomain(StrEnum):
    APPLICATION = "APPLICATION"
    CONVERSATION = "CONVERSATION"
    MEMORY = "MEMORY"
    COGNITION = "COGNITION"
    EMOTION = "EMOTION"
    RELATIONSHIP = "RELATIONSHIP"
    GOAL = "GOAL"
    PROCEDURE = "PROCEDURE"
    EXECUTION = "EXECUTION"
    MODEL = "MODEL"
    TOOL = "TOOL"
    RUNTIME = "RUNTIME"
    COMMUNICATION = "COMMUNICATION"


class DiagnosticCode(StrEnum):
    SESSION_AUTHENTICATED = "SESSION_AUTHENTICATED"
    CONSENT_APPROVAL_RECORDED = "CONSENT_APPROVAL_RECORDED"
    STATUS_READ = "STATUS_READ"
    TURN_ADMITTED = "TURN_ADMITTED"
    TURN_VALIDATED = "TURN_VALIDATED"
    RESPONSE_OFFERED = "RESPONSE_OFFERED"
    PRESENCE_RECORDED = "PRESENCE_RECORDED"
    DELIVERY_ACKNOWLEDGED = "DELIVERY_ACKNOWLEDGED"
    REQUEST_FAILED = "REQUEST_FAILED"
    # Vocabulary for later owner instrumentation; not evidence of those stages.
    DECISION = "DECISION"
    OPERATION_ADMITTED = "OPERATION_ADMITTED"
    OPERATION_FINISHED = "OPERATION_FINISHED"
    INFERENCE_FINISHED = "INFERENCE_FINISHED"
    CONTEXT_PREPARED = "CONTEXT_PREPARED"
    INFERENCE_SKIPPED = "INFERENCE_SKIPPED"
    RESPONSE_COMMITTED = "RESPONSE_COMMITTED"
    CONTEXT_RETRY = "CONTEXT_RETRY"
    OPERATION_CLAIMED = "OPERATION_CLAIMED"
    OWNER_COMMITTED = "OWNER_COMMITTED"
    OWNER_REPLAYED = "OWNER_REPLAYED"
    OPERATION_ATTEMPT_FAILED = "OPERATION_ATTEMPT_FAILED"
    CONTEXT_COMPONENT = "CONTEXT_COMPONENT"
    RETRIEVAL_CANDIDATE = "RETRIEVAL_CANDIDATE"
    RETRIEVAL_STAGE = "RETRIEVAL_STAGE"
    GOAL_EVALUATION_RESULT = "GOAL_EVALUATION_RESULT"
    EXECUTION_GATE_DECISION = "EXECUTION_GATE_DECISION"
    TOOL_INVOCATION_FINISHED = "TOOL_INVOCATION_FINISHED"
    TOOL_RESULT_STAGED = "TOOL_RESULT_STAGED"
    PROCEDURE_RESULT_RECONCILED = "PROCEDURE_RESULT_RECONCILED"


class DiagnosticRoute(StrEnum):
    MODEL = "MODEL"
    CLOCK = "CLOCK"
    TEXT_ANALYSIS = "TEXT_ANALYSIS"
    PREFERENCE_RECALL = "PREFERENCE_RECALL"
    PERSONAL_FACT_RECALL = "PERSONAL_FACT_RECALL"
    ENTITY_RECALL = "ENTITY_RECALL"
    ENTITY_REPORT = "ENTITY_REPORT"
    ENTITY_CLARIFICATION = "ENTITY_CLARIFICATION"
    MEANING_RECALL = "MEANING_RECALL"
    KNOWLEDGE_RECALL = "KNOWLEDGE_RECALL"
    PROCEDURE_GUIDANCE = "PROCEDURE_GUIDANCE"
    GOAL_DIALOGUE = "GOAL_DIALOGUE"
    MEANING_CHANGE = "MEANING_CHANGE"


class ContextCategory(StrEnum):
    BASE = "BASE"
    CAPABILITY = "CAPABILITY"
    TEMPORAL = "TEMPORAL"
    DATED_RECALL = "DATED_RECALL"
    PRAGMATIC = "PRAGMATIC"
    CORRECTION_AUTHORITY = "CORRECTION_AUTHORITY"
    GROUNDING = "GROUNDING"
    OBJECTIVE_REFERENCE = "OBJECTIVE_REFERENCE"
    CORRECTION_PRECEDENCE = "CORRECTION_PRECEDENCE"
    TOPIC_TRANSITION = "TOPIC_TRANSITION"
    DIALOGUE = "DIALOGUE"
    AFFECT = "AFFECT"
    REACTION = "REACTION"
    GOAL_REFLECTION = "GOAL_REFLECTION"
    PROCEDURE = "PROCEDURE"
    PROCEDURE_PROGRESS = "PROCEDURE_PROGRESS"
    MEANING = "MEANING"
    MEMORY = "MEMORY"
    SUMMARY = "SUMMARY"
    EPISODE = "EPISODE"
    HISTORICAL_TURNS = "HISTORICAL_TURNS"
    TOPIC_RECALL = "TOPIC_RECALL"
    INTENT = "INTENT"
    SUBJECTIVE = "SUBJECTIVE"
    APPROACH = "APPROACH"
    RECENT_HISTORY = "RECENT_HISTORY"
    CURRENT_INPUT = "CURRENT_INPUT"
    PROACTIVE = "PROACTIVE"
    FALLBACK = "FALLBACK"
    OTHER_SYSTEM = "OTHER_SYSTEM"


class ProcessingDecision(StrEnum):
    INCLUDED = "INCLUDED"
    NO_CONTENT = "NO_CONTENT"
    GATE_SKIPPED = "GATE_SKIPPED"
    BUDGET_EXCLUDED = "BUDGET_EXCLUDED"
    REPLACED = "REPLACED"
    TRUNCATED = "TRUNCATED"
    SELECTED = "SELECTED"
    SOURCE_CAP = "SOURCE_CAP"
    RESULT_LIMIT = "RESULT_LIMIT"
    FORMATTING_EXCLUDED = "FORMATTING_EXCLUDED"
    NO_QUERY = "NO_QUERY"
    NO_FOCUS = "NO_FOCUS"
    NO_CANDIDATES = "NO_CANDIDATES"
    UNRECORDED = "UNRECORDED"
    ABSTAINED = "ABSTAINED"
    PROPOSAL_ACCEPTED = "PROPOSAL_ACCEPTED"
    PROPOSAL_PENDING_REVIEW = "PROPOSAL_PENDING_REVIEW"
    AUTHORIZED = "AUTHORIZED"
    BLOCKED = "BLOCKED"
    STALE = "STALE"
    FAILED = "FAILED"
    VERIFIED = "VERIFIED"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"
    INVALIDATED = "INVALIDATED"


class RetrievalSource(StrEnum):
    USER_MEMORY = "USER_MEMORY"
    EPISODE = "EPISODE"


class DiagnosticOutcome(StrEnum):
    SUCCESS = "SUCCESS"
    REJECTED = "REJECTED"
    DEFERRED = "DEFERRED"
    FAILED = "FAILED"


class DiagnosticReason(StrEnum):
    COMPLETED = "COMPLETED"
    REPLAYED = "REPLAYED"
    NOT_AUTHORIZED = "NOT_AUTHORIZED"
    STALE_EVIDENCE = "STALE_EVIDENCE"
    STALE = "STALE"
    CONFLICT = "CONFLICT"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    INVALID_REQUEST = "INVALID_REQUEST"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    BUDGET = "BUDGET"
    NOT_REQUIRED = "NOT_REQUIRED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class DiagnosticEvent:
    user_id: UUID
    instance_id: UUID
    trace_id: UUID
    severity: Severity
    domain: DiagnosticDomain
    code: DiagnosticCode
    outcome: DiagnosticOutcome
    reason: DiagnosticReason
    turn_id: UUID | None = None
    response_id: UUID | None = None
    event_id: UUID | None = None
    operation_id: UUID | None = None
    profile_id: UUID | None = None
    profile_revision: int | None = None
    route: DiagnosticRoute | None = None
    duration_ms: int | None = None
    message_count: int | None = None
    context_chars: int | None = None
    context_category: ContextCategory | None = None
    processing_decision: ProcessingDecision | None = None
    source_type: RetrievalSource | None = None
    source_id: UUID | None = None
    candidate_rank: int | None = None
    candidate_score_millionths: int | None = None
    budget_chars: int | None = None
    attempt: int | None = None

    def __post_init__(self):
        # Strict allowlist; do not coerce arbitrary strings or include rejected
        # input in exceptions. No text/message/payload/exception field exists.
        for value in (self.user_id,self.instance_id,self.trace_id):
            if type(value) is not UUID:
                raise ValueError("invalid diagnostic scope")
        for value in (self.turn_id,self.response_id,self.event_id,
                      self.operation_id,self.profile_id,self.source_id):
            if value is not None and type(value) is not UUID:
                raise ValueError("invalid diagnostic reference")
        for value,kind in (
            (self.severity,Severity),(self.domain,DiagnosticDomain),
            (self.code,DiagnosticCode),(self.outcome,DiagnosticOutcome),
            (self.reason,DiagnosticReason),
        ):
            if type(value) is not kind:
                raise ValueError("invalid diagnostic vocabulary")
        if self.profile_revision is not None and (
            self.profile_id is None or type(self.profile_revision) is not int
            or not 1<=self.profile_revision<=2**63-1
        ):
            raise ValueError("invalid diagnostic profile revision")
        if self.route is not None and type(self.route) is not DiagnosticRoute:
            raise ValueError("invalid diagnostic route")
        for value,kind in ((self.context_category,ContextCategory),
                           (self.processing_decision,ProcessingDecision),
                           (self.source_type,RetrievalSource)):
            if value is not None and type(value) is not kind:
                raise ValueError("invalid processing diagnostic vocabulary")
        if (self.source_id is None)!=(self.source_type is None):
            raise ValueError("incomplete retrieval reference")
        if self.candidate_rank is not None and (type(self.candidate_rank) is not int
            or not 1<=self.candidate_rank<=32 or self.source_id is None):
            raise ValueError("invalid candidate rank")
        if self.attempt is not None and (type(self.attempt) is not int or not 1<=self.attempt<=2):
            raise ValueError("invalid context attempt")
        for value in (self.duration_ms,self.message_count,self.context_chars,self.budget_chars,
                      self.candidate_score_millionths):
            if value is not None and (type(value) is not int or not 0<=value<=2**31-1):
                raise ValueError("invalid diagnostic measurement")


@dataclass(frozen=True, slots=True)
class DiagnosticRecord:
    record_id: UUID
    recorded_at: datetime
    event: DiagnosticEvent


@dataclass(frozen=True, slots=True)
class DiagnosticPage:
    records: tuple[DiagnosticRecord,...]
    truncated: bool


@dataclass(frozen=True, slots=True)
class DiagnosticStats:
    retained: int
    dropped_capacity: int
    dropped_busy: int
    expired: int


class DiagnosticBuffer:
    """Bounded in-memory ring, nonblocking producers; readers are bounded.

    No worker thread, file/network writes, database calls or external callbacks
    on the emit path. Busy-drop count is best-effort under simultaneous
    contention; capacity/expiry counts are maintained under the buffer lock.
    Stats are trusted local process metadata, not exposed to scoped clients
    because global counts can reveal other tenants' activity.
    """
    def __init__(self, *, capacity=1024, retention_seconds=900,
                 minimum_level=Severity.INFO):
        if type(capacity) is not int or not 1<=capacity<=8192:
            raise ValueError("invalid diagnostic capacity")
        if type(retention_seconds) is not int or not 1<=retention_seconds<=86400:
            raise ValueError("invalid diagnostic retention")
        if type(minimum_level) is not Severity:
            raise ValueError("invalid diagnostic level")
        self._capacity=capacity
        self._retention=retention_seconds
        self._minimum=minimum_level
        self._records=deque()
        self._lock=Lock()
        self._dropped_capacity=0
        self._dropped_busy=0
        self._expired=0

    def _expire(self,now):
        while self._records and now-self._records[0][0]>=self._retention:
            self._records.popleft()
            self._expired+=1

    @property
    def minimum_level(self):
        with self._lock:
            return self._minimum

    def set_minimum_level(self,level):
        """Trusted operator configuration only, not a client permission."""
        if type(level) is not Severity:
            raise ValueError("invalid diagnostic level")
        with self._lock:
            self._minimum=level

    def emit(self,event):
        if type(event) is not DiagnosticEvent:
            raise ValueError("invalid diagnostic event")
        if not self._lock.acquire(blocking=False):
            self._dropped_busy+=1
            return False
        try:
            if event.severity<self._minimum:
                return False
            now=monotonic()
            self._expire(now)
            if len(self._records)>=self._capacity:
                self._records.popleft()
                self._dropped_capacity+=1
            self._records.append((now,DiagnosticRecord(
                uuid4(),datetime.now(timezone.utc),event)))
            return True
        finally:
            self._lock.release()

    def read(self,user_id,instance_id,*,limit=100,minimum_level=Severity.TRACE,
             domain=None,trace_id=None):
        """Internal scoped projection, most recent first. No global counts."""
        if (type(user_id) is not UUID or type(instance_id) is not UUID
            or type(limit) is not int or not 1<=limit<=200
            or type(minimum_level) is not Severity
            or (domain is not None and type(domain) is not DiagnosticDomain)
            or (trace_id is not None and type(trace_id) is not UUID)):
            raise ValueError("invalid diagnostic filter")
        found=[]
        with self._lock:
            self._expire(monotonic())
            for _,record in reversed(self._records):
                e=record.event
                if (e.user_id==user_id and e.instance_id==instance_id
                    and e.severity>=minimum_level
                    and (domain is None or domain is e.domain)
                    and (trace_id is None or trace_id==e.trace_id)):
                    found.append(record)
                    if len(found)>limit:
                        break
        return DiagnosticPage(tuple(found[:limit]),len(found)>limit)

    def _collection_batch(self,user_id,instance_id,limit):
        """Trusted collector snapshots oldest pending records; no IO under lock."""
        if (type(user_id) is not UUID or type(instance_id) is not UUID
            or type(limit) is not int or not 1<=limit<=200):
            raise ValueError("invalid diagnostic collection scope")
        found=[]
        with self._lock:
            self._expire(monotonic())
            for _,record in self._records:
                if record.event.user_id==user_id and record.event.instance_id==instance_id:
                    expires=record.recorded_at+timedelta(seconds=min(self._retention,900))
                    found.append((record,expires))
                    if len(found)==limit:
                        break
        return tuple(found)

    def _acknowledge_collection(self,record_ids):
        """Remove only exact committed batch records, not concurrent arrivals."""
        ids=frozenset(record_ids)
        with self._lock:
            self._records=deque((t,r) for t,r in self._records if r.record_id not in ids)

    def stats(self):
        with self._lock:
            self._expire(monotonic())
            return DiagnosticStats(len(self._records),self._dropped_capacity,
                                   self._dropped_busy,self._expired)


def emit_diagnostic(buffer,**fields):
    """Best-effort trusted producer boundary; never echo exceptions or input.

    A sink failure is not an authoritative domain failure. Production callers
    inject the bounded DiagnosticBuffer; no custom blocking sink on the hot path.
    """
    if type(buffer) is not DiagnosticBuffer:
        return False
    try:
        return buffer.emit(DiagnosticEvent(**fields))
    except Exception:
        return False


@dataclass(frozen=True,slots=True)
class DiagnosticSpan:
    """Trusted request correlation; no authority or private payload."""
    buffer: DiagnosticBuffer
    user_id: UUID
    instance_id: UUID
    trace_id: UUID
    turn_id: UUID

    def matches(self,user_id,instance_id,turn_id):
        return (type(self.buffer) is DiagnosticBuffer and
                (self.user_id,self.instance_id,self.turn_id)==(user_id,instance_id,turn_id))

    def observe(self,domain,code,*,severity=Severity.DEBUG,outcome=DiagnosticOutcome.SUCCESS,
                reason=DiagnosticReason.COMPLETED,**metadata):
        return emit_diagnostic(self.buffer,user_id=self.user_id,instance_id=self.instance_id,
            trace_id=self.trace_id,turn_id=self.turn_id,domain=domain,code=code,
            severity=severity,outcome=outcome,reason=reason,**metadata)
