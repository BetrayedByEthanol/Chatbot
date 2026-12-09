"""Best-effort operation-correlated instrumentation for existing P0 runners.

No new worker claims, scheduling, retries or authority. Observations contain
only typed metadata; private prompts, draft/result bodies and exceptions are
never copied. One trace per observed attempt, stable operation reference.
"""
from contextlib import contextmanager
from time import monotonic_ns
from uuid import uuid4

from .diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticOutcome,
    DiagnosticReason,Severity,emit_diagnostic,
)


class OperationObservation:
    def __init__(self,buffer,lease,domain):
        self._buffer=buffer
        self._lease=lease
        self._domain=domain
        self._trace=uuid4()
        self._started=monotonic_ns()

    def observe(self,code,*,domain=None,severity=Severity.DEBUG,outcome=DiagnosticOutcome.SUCCESS,
                reason=DiagnosticReason.COMPLETED,**measurements):
        return emit_diagnostic(self._buffer,user_id=self._lease.user_id,
            instance_id=self._lease.instance_id,operation_id=self._lease.operation_id,
            trace_id=self._trace,domain=domain or self._domain,code=code,
            severity=severity,outcome=outcome,reason=reason,**measurements)

    def invoke(self,method,messages,**kwargs):
        from .conversation_contracts import ModelUnavailable
        started=monotonic_ns()
        counts={"message_count":len(messages),"context_chars":sum(len(m.content) for m in messages)}
        try:
            result=method(messages,**kwargs)
        except Exception as exc:
            self.observe(DiagnosticCode.INFERENCE_FINISHED,domain=DiagnosticDomain.MODEL,
                severity=Severity.ERROR,outcome=DiagnosticOutcome.FAILED,
                reason=DiagnosticReason.MODEL_UNAVAILABLE if isinstance(exc,ModelUnavailable)
                       else DiagnosticReason.INTERNAL_ERROR,
                duration_ms=(monotonic_ns()-started)//1_000_000,**counts)
            raise
        self.observe(DiagnosticCode.INFERENCE_FINISHED,domain=DiagnosticDomain.MODEL,
                     duration_ms=(monotonic_ns()-started)//1_000_000,**counts)
        return result

    def committed(self,replayed):
        self.observe(DiagnosticCode.OWNER_REPLAYED if replayed else DiagnosticCode.OWNER_COMMITTED,
            reason=DiagnosticReason.REPLAYED if replayed else DiagnosticReason.COMPLETED)

    def finished(self):
        self.observe(DiagnosticCode.OPERATION_FINISHED,domain=DiagnosticDomain.EXECUTION,
                     severity=Severity.INFO,duration_ms=(monotonic_ns()-self._started)//1_000_000)


@contextmanager
def observe_attempt(buffer,lease,domain):
    """Wrap the actual leased attempt; failure is not a terminal status."""
    if type(buffer) is not DiagnosticBuffer:
        yield None
        return
    from .conversation_contracts import ModelUnavailable
    from .operation_contracts import StaleOperation
    from .runtime import PermissionDenied,StaleSelection,VersionConflict
    observation=OperationObservation(buffer,lease,domain)
    observation.observe(DiagnosticCode.OPERATION_CLAIMED,domain=DiagnosticDomain.EXECUTION)
    try:
        yield observation
    except Exception as exc:
        reason=(DiagnosticReason.MODEL_UNAVAILABLE if isinstance(exc,ModelUnavailable)
                else DiagnosticReason.STALE if isinstance(exc,(StaleOperation,StaleSelection))
                else DiagnosticReason.NOT_AUTHORIZED if isinstance(exc,PermissionDenied)
                else DiagnosticReason.CONFLICT if isinstance(exc,VersionConflict)
                else DiagnosticReason.UNKNOWN)
        observation.observe(DiagnosticCode.OPERATION_ATTEMPT_FAILED,domain=DiagnosticDomain.EXECUTION,
            severity=Severity.WARNING,outcome=DiagnosticOutcome.FAILED,reason=reason,
            duration_ms=(monotonic_ns()-observation._started)//1_000_000)
        raise


def invoke_observed(observation,method,messages,**kwargs):
    return observation.invoke(method,messages,**kwargs) if observation is not None else method(messages,**kwargs)


@contextmanager
def configured_worker_diagnostics(dsn):
    """Opt-in reuse of the F2a collector, independently owned by each host."""
    import os
    import sys
    from uuid import UUID
    from .diagnostic_maintenance import DiagnosticMaintenance
    user=os.environ.get("PERSONA_DIAGNOSTIC_COLLECTION_USER_ID")
    instance=os.environ.get("PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID")
    if not user and not instance:
        yield None
        return
    if not user or not instance:
        raise ValueError("diagnostic collection requires both scope identifiers")
    try:
        level=Severity[os.environ.get("PERSONA_DIAGNOSTIC_LEVEL","INFO").upper()]
        uid,iid=UUID(user),UUID(instance)
    except (ValueError,KeyError):
        raise ValueError("invalid diagnostic collection configuration") from None
    buffer=DiagnosticBuffer(minimum_level=level)
    with DiagnosticMaintenance(dsn,buffer,uid,iid,
            report=lambda message:sys.stderr.write(message+"\n")):
        yield buffer
