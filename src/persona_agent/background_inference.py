"""C4-R8 bounded failure metadata and exact, terminal inference retry fences.

The producer still stages ranges and P0 owns all operations. No provider text,
exception strings, or hidden reasoning are persisted by these failure paths.
"""
from dataclasses import dataclass
from uuid import UUID

from .cognitive_contracts import COGNITIVE_OPERATION, CognitiveFailureCode, InvalidCognitiveProposal
from .conversation_contracts import ModelUnavailable
from .expectation_contracts import ExpectationVersionConflict
from .model_gateway import GatewayFailureCategory
from .summary_contracts import SUMMARY_OPERATION, InvalidSummary

# The owner operations already have a 300s hard timeout. A transport timeout
# is not a lease; 120s development inference needs room for assembly/commit.
INFERENCE_LEASE_SECONDS = 300
_PREFIX = "background_inference:"
_CATEGORIES = frozenset({"MODEL_UNAVAILABLE", "INVALID_SUMMARY", "EXPECTATION_CONFLICT"}
                        | {c.value for c in GatewayFailureCategory}
                        | {"COGNITIVE_" + c.value for c in CognitiveFailureCode})
_INFERENCE_TYPES = frozenset({SUMMARY_OPERATION, COGNITIVE_OPERATION})


def failure_reason(exc: Exception) -> str:
    if isinstance(exc, ModelUnavailable):
        category = getattr(exc, "gateway_failure_category", None)
        value = category.value if type(category) is GatewayFailureCategory else "MODEL_UNAVAILABLE"
    elif isinstance(exc, InvalidSummary):
        value = "INVALID_SUMMARY"
    elif isinstance(exc, InvalidCognitiveProposal):
        value = "COGNITIVE_" + exc.code.value if type(exc.code) is CognitiveFailureCode else "COGNITIVE_INVALID_PROPOSAL"
    elif isinstance(exc, ExpectationVersionConflict):
        value = "EXPECTATION_CONFLICT"
    else:
        raise TypeError("unsupported background inference failure")
    return _PREFIX + value


def stored_failure_category(operation_type: str, reason: str | None) -> str | None:
    """Expose an exact allowlisted code only; never expose arbitrary legacy errors."""
    if operation_type not in _INFERENCE_TYPES or not isinstance(reason, str):
        return None
    if not reason.startswith(_PREFIX):
        return None
    category = reason[len(_PREFIX):]
    return category if category in _CATEGORIES else None


@dataclass(frozen=True)
class FailedInferenceRetry:
    operation_id: UUID
    expected_version: int

    def __post_init__(self):
        if type(self.operation_id) is not UUID or type(self.expected_version) is not int or self.expected_version < 1:
            raise ValueError("exact failed operation ID and positive version required")


def require_failed_retry(cur, target, job, operation_type, user_id, instance_id,
                         generation, mode, *, uncommitted):
    """Called under the producer's selection/conversation/job locks.

    Stale IDs, advanced watermarks and a newer admission all fail closed.
    Existing owner enqueue handles its own subsequent authority checks.
    """
    from .runtime import VersionConflict
    if (mode != "FOREGROUND" or not uncommitted or job is None
            or job["operation_id"] != target.operation_id
            or job["operation_status"] != "FAILED"):
        raise VersionConflict("failed inference is not the current uncommitted Foreground range")
    cur.execute("""SELECT version,status,operation_type,selection_generation,effect_class,
        effect_status,execution_policy,task_id,checkpoint_ref,result_ref,background_epoch
        FROM operations WHERE operation_id=%s AND user_id=%s AND instance_id=%s FOR SHARE""",
        (target.operation_id, user_id, instance_id))
    row = cur.fetchone()
    if (row is None or row["version"] != target.expected_version or row["status"] != "FAILED"
            or row["operation_type"] != operation_type or row["selection_generation"] != generation
            or row["effect_class"] != "NONE" or row["effect_status"] != "PREPARED"
            or row["execution_policy"] != "FOREGROUND_ASYNC" or row["task_id"] is not None
            or row["checkpoint_ref"] is not None or row["result_ref"] is not None
            or row["background_epoch"] is not None):
        raise VersionConflict("failed inference version or owner eligibility changed")


def retry_failed_inference(connection, actor, instance_id: UUID, target: FailedInferenceRetry):
    """Trusted local operator dispatch; exact owner checks happen again at staging.

    This is not a browser/application-session command and cannot retry arbitrary
    operations. No DB mutation happens here; only the chosen producer may stage.
    """
    from psycopg.rows import dict_row
    from .lifecycle import TrustedPlatformActor
    from .operation_contracts import require_idle
    from .runtime import PermissionDenied
    if type(actor) is not TrustedPlatformActor or actor.source_id != "background-inference.operator":
        raise PermissionDenied("trusted local inference operator required")
    require_idle(connection)
    with connection.cursor(row_factory=dict_row) as cur:
        cur.execute("""SELECT o.operation_type,o.selection_generation,
                coalesce(s.conversation_id,c.conversation_id) AS conversation_id
            FROM operations o LEFT JOIN conversation_summary_jobs s
                ON s.operation_id=o.operation_id AND s.user_id=o.user_id AND s.instance_id=o.instance_id
            LEFT JOIN cognitive_jobs c
                ON c.operation_id=o.operation_id AND c.user_id=o.user_id AND c.instance_id=o.instance_id
            WHERE o.operation_id=%s AND o.user_id=%s AND o.instance_id=%s""",
            (target.operation_id, actor.user_id, instance_id))
        row = cur.fetchone()
    if row is None or row["conversation_id"] is None or row["operation_type"] not in _INFERENCE_TYPES:
        raise PermissionDenied("operation is not a scoped summary or cognition range")
    if row["operation_type"] == SUMMARY_OPERATION:
        from .summary_memory import schedule_summary
        owner = schedule_summary
        source_id = "summary.operator"
    else:
        from .cognitive_engine import schedule_cognition
        owner = schedule_cognition
        source_id = "cognition.operator"
    return owner(connection, TrustedPlatformActor(user_id=actor.user_id, source_id=source_id),
                 row["conversation_id"], instance_id, row["selection_generation"],
                 retry_failed=True, failed_retry=target)
