"""MVP-01D conversation-owned, bounded natural-language response dispatch.

Selection from the persisted authenticated input occurs in the application
orchestration layer, not in the local transport adapter. Registered tools
remain authoritative over admission, side effects, persistence and recovery.
"""

from uuid import UUID
from time import monotonic_ns

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .diagnostics import DiagnosticSpan,DiagnosticDomain,DiagnosticCode,DiagnosticRoute,ProcessingDecision,DiagnosticReason
from .conversation import respond_to_text, _require_actor
from .conversation_contracts import TextModelGateway, TextResponseResult
from .operation_contracts import require_idle
from .response_decisions import decide_response
from .preference_recall import respond_with_preference_recall
from .runtime import PermissionDenied
from .tool_contracts import SlowTextToolCommand
from .tool_gateway import respond_to_text_analysis, respond_with_time


def respond_to_user_text(
    connection: Connection, actor: TrustedActor, turn_id: UUID,
    gateway: TextModelGateway,
    *, default_timezone: str = "UTC", max_words: int = 5,
    await_seconds: float = 0.05, diagnostic_span: DiagnosticSpan | None = None,
) -> TextResponseResult:
    """Make one high-precision response decision for an authenticated turn.

    No operation is admitted based on model-generated content. This read is
    not held open during inference or worker admission; the chosen existing
    domain response path rechecks selection/current-turn/revision fencing.
    """
    require_idle(connection)
    _require_actor(actor)
    with connection.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT t.input_text,t.temporal_context,t.conversation_id,t.instance_id,t.sequence
               FROM conversation_turns t
               JOIN conversations c ON c.conversation_id=t.conversation_id
                 AND c.user_id=t.user_id AND c.instance_id=t.instance_id
               WHERE t.turn_id=%s AND t.user_id=%s""",
            (turn_id,actor.user_id),
        )
        item=cur.fetchone()
    if item is None:
        raise PermissionDenied("response input outside authenticated scope")

    # Use the persisted ingress zone, not a different host setting on retry.
    # An absent zone retains the existing explicitly labeled UTC fallback;
    # the temporal snapshot itself never treats that fallback as user-local.
    snapshot=item["temporal_context"]
    zone=(snapshot["timezone_name"] or "UTC"
          if snapshot is not None else default_timezone)
    span=(diagnostic_span if type(diagnostic_span) is DiagnosticSpan
          and diagnostic_span.matches(actor.user_id,item["instance_id"],turn_id) else None)
    started=monotonic_ns() if span is not None else None
    decision=decide_response(item["input_text"],default_timezone=zone)
    if span is not None:
        # Distinguish the rule preflight from the subsequent actual path
        # (which can change for a grounded entity clarification).
        span.observe(DiagnosticDomain.CONVERSATION,DiagnosticCode.DECISION,
                     route=DiagnosticRoute(decision.route),processing_decision=ProcessingDecision.SELECTED,
                     duration_ms=(monotonic_ns()-started)//1_000_000)
    def dispatched(route):
        if span is not None:
            span.observe(DiagnosticDomain.CONVERSATION,DiagnosticCode.DECISION,
                         route=DiagnosticRoute(route))
    def direct_reply(route, method, *args, **kwargs):
        reply=method(*args,**kwargs)
        # Observe only completed non-replayed direct paths. The selected
        # route by itself is not evidence that inference was skipped.
        if span is not None and not reply.replayed:
            span.observe(DiagnosticDomain.CONVERSATION,DiagnosticCode.INFERENCE_SKIPPED,
                route=DiagnosticRoute(route),reason=DiagnosticReason.NOT_REQUIRED,
                response_id=reply.response_id)
        return reply
    if decision.route=="PREFERENCE_RECALL":
        dispatched(decision.route)
        return direct_reply(decision.route,respond_with_preference_recall,connection,actor,turn_id)
    if decision.route=="KNOWLEDGE_RECALL":
        dispatched(decision.route)
        from .knowledge_memory import respond_with_knowledge_recall
        return direct_reply(decision.route,respond_with_knowledge_recall,connection,actor,turn_id)
    if decision.route=="MEANING_RECALL":
        dispatched(decision.route)
        from .personal_meaning import respond_with_meaning_recall
        return direct_reply(decision.route,respond_with_meaning_recall,connection,actor,turn_id)
    if decision.route=="PERSONAL_FACT_RECALL":
        dispatched(decision.route)
        from .personal_fact_recall import respond_with_personal_fact_recall
        return direct_reply(decision.route,respond_with_personal_fact_recall,connection,actor,turn_id)
    if decision.route in ("ENTITY_RECALL","ENTITY_REPORT"):
        dispatched(decision.route)
        from .entity_recall import respond_with_entity_recall
        return direct_reply(decision.route,respond_with_entity_recall,
            connection,actor,turn_id,report=decision.route=="ENTITY_REPORT",
        )
    # A short relation phrase is not a standalone command. Only a previous
    # delivered grounded choice makes it a candidate for a direct reply.
    from .entity_reference import entity_clarification_relation
    if entity_clarification_relation(item["input_text"]) is not None:
        from .entity_recall import adjacent_entity_clarification,respond_with_entity_recall
        with connection.cursor(row_factory=dict_row) as cur:
            pending=adjacent_entity_clarification(
                cur,user_id=actor.user_id,instance_id=item["instance_id"],
                conversation_id=item["conversation_id"],sequence=item["sequence"],
            )
        if pending is not None:
            dispatched("ENTITY_CLARIFICATION")
            return direct_reply("ENTITY_CLARIFICATION",respond_with_entity_recall,connection,actor,turn_id)
    if decision.route=="CLOCK":
        dispatched(decision.route)
        return direct_reply(decision.route,respond_with_time,
            connection,actor,turn_id,timezone_name=decision.timezone_name,
        )
    if decision.route=="TEXT_ANALYSIS":
        if actor.application_session_id is not None:
            raise PermissionDenied("asynchronous dispatch is not enabled for application sessions")
        dispatched(decision.route)
        return direct_reply(decision.route,respond_to_text_analysis,
            connection,actor,SlowTextToolCommand(
                turn_id=turn_id,max_words=max_words,
            ),await_seconds=await_seconds,
            **({"diagnostic_span":span} if span is not None else {}),
        )
    dispatched("MODEL")  # dispatch path, not proof of an inference call
    return respond_to_text(connection,actor,turn_id,gateway,
                           adaptive_meaning_change=True,adaptive_goal_dialogue=True,
                           adaptive_procedure_guidance=True,
                           **({"diagnostic_span":span} if span is not None else {}))
