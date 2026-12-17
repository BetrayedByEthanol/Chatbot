"""MVP-07A authenticated local text application.

No HTTP listener, raw domain-command dispatcher, platform/worker callback,
external effects or client-controlled provider settings. Explicit client ACK
is a statement of accepted delivery, not proof of user perception.
"""
import hashlib
import json
from uuid import uuid4
from time import monotonic_ns

import psycopg
from psycopg.rows import dict_row
from pydantic import ValidationError

from .application_auth import authenticate_application
from .application_contracts import ApplicationEnvelope
from .diagnostics import (
    DiagnosticBuffer, DiagnosticCode, DiagnosticDomain, DiagnosticOutcome, DiagnosticSpan,
    DiagnosticReason, Severity, emit_diagnostic,
)
from .conversation import _selection,ingest_text,acknowledge_text_delivery
from .conversation_contracts import TextInputCommand,StaleConversation,ModelUnavailable,InvalidatedResponse
from .lifecycle import PrimaryActivityCommand,record_primary_activity
from .response_decisions import decide_response
from .response_orchestrator import respond_to_user_text
from .runtime import PermissionDenied,StaleSelection,IdempotencyConflict,VersionConflict

MAX_REQUEST_BYTES=65536


def _scope(cur,identity):
    _selection(cur,identity.actor,identity.instance_id,identity.generation,identity.conversation_id)


def _turn(cur,identity,turn_id):
    cur.execute(
        """SELECT input_text FROM conversation_turns WHERE turn_id=%s AND user_id=%s
           AND instance_id=%s AND conversation_id=%s AND selection_generation=%s""",
        (turn_id,identity.user_id,identity.instance_id,identity.conversation_id,identity.generation),
    )
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("turn unavailable")
    return row


def _request_key(identity,action,key):
    # Fixed-length, domain-separated key. A renewed credential for the same
    # conversation and selection retains the original message retry identity.
    scope=f"{identity.conversation_id}:{identity.generation}:{action}:"
    return "application:"+hashlib.sha256((scope+key).encode("utf-8")).hexdigest()


def _allowed_route(text):
    if decide_response(text).route=="TEXT_ANALYSIS":
        raise PermissionDenied("asynchronous capability not enabled for this application")


def _offer(connection,identity,reply):
    """Persist correlation before returning bytes; never auto-ACK a write."""
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _scope(cur,identity)
            cur.execute(
                """SELECT c.last_input_turn_id FROM conversations c
                   WHERE c.conversation_id=%s AND c.user_id=%s AND c.instance_id=%s FOR SHARE""",
                (identity.conversation_id,identity.user_id,identity.instance_id),
            )
            conversation=cur.fetchone()
            cur.execute(
                """SELECT response_id,turn_id,model_id,response_text,delivery_status
                   FROM conversation_responses WHERE response_id=%s AND turn_id=%s
                   AND user_id=%s AND instance_id=%s AND conversation_id=%s
                   AND selection_generation=%s""",
                (reply.response_id,reply.turn_id,identity.user_id,identity.instance_id,
                 identity.conversation_id,identity.generation),
            )
            row=cur.fetchone()
            if row is None or conversation is None:
                raise PermissionDenied("response unavailable")
            if row["delivery_status"]=="GENERATED" and conversation["last_input_turn_id"]!=row["turn_id"]:
                raise StaleConversation("generated response superseded")
            from .response_lineage import require_response_lineage
            require_response_lineage(cur,identity.user_id,identity.instance_id,row["response_id"])
            cur.execute(
                """INSERT INTO application_delivery_offers(session_id,response_id,user_id,instance_id,
                       conversation_id,selection_generation) VALUES (%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(session_id,response_id) DO NOTHING""",
                (identity.session_id,row["response_id"],identity.user_id,identity.instance_id,
                 identity.conversation_id,identity.generation),
            )
            return {"type":"reply","response_id":str(row["response_id"]),"turn_id":str(row["turn_id"]),
                    "text":row["response_text"],"model_id":row["model_id"],
                    "delivery_status":row["delivery_status"],"replayed":reply.replayed}


def _status(connection,identity):
    """Reconnect metadata only; no raw worker input/output, leases or errors."""
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _scope(cur,identity)
            cur.execute(
                """SELECT t.turn_id,t.status,r.response_id,r.delivery_status,
                          CASE WHEN r.response_id IS NULL THEN NULL
                               WHEN NOT source_not_withdrawn(t.user_id,t.instance_id,t.turn_id)
                               THEN 'INVALIDATED'
                               WHEN r.delivery_status='GENERATED' AND r.role_revision<>(
                                   SELECT p.role_revision FROM persona_instances i
                                   JOIN persona_definitions p ON p.id=i.persona_id
                                   WHERE i.user_id=r.user_id AND i.id=r.instance_id)
                               THEN 'INVALIDATED'
                               WHEN NOT EXISTS (SELECT 1 FROM conversation_response_lineage l
                                   WHERE l.response_id=r.response_id AND l.user_id=r.user_id
                                     AND l.instance_id=r.instance_id)
                                 AND NOT EXISTS (SELECT 1 FROM conversation_response_raw_lineage raw
                                   WHERE raw.response_id=r.response_id AND raw.user_id=r.user_id
                                     AND raw.instance_id=r.instance_id)
                                 AND NOT entity_response_has_evidence(r.response_id,r.user_id,r.instance_id)
                               THEN 'UNTRACKED'
                               WHEN response_lineage_current(r.response_id,r.user_id,r.instance_id)
                               THEN 'CURRENT' ELSE 'INVALIDATED' END AS source_status
                   FROM conversations c JOIN conversation_turns t ON t.turn_id=c.last_input_turn_id
                   LEFT JOIN conversation_responses r ON r.turn_id=t.turn_id
                     AND r.user_id=t.user_id AND r.instance_id=t.instance_id
                     AND r.conversation_id=t.conversation_id
                   WHERE c.conversation_id=%s AND c.user_id=%s AND c.instance_id=%s
                     AND t.selection_generation=%s""",
                (identity.conversation_id,identity.user_id,identity.instance_id,identity.generation),
            )
            latest=cur.fetchone()
            cur.execute(
                """SELECT t.operation_id,o.status,t.followup_state
                   FROM conversation_tool_calls t JOIN operations o ON o.operation_id=t.operation_id
                     AND o.user_id=t.user_id AND o.instance_id=t.instance_id
                   WHERE t.conversation_id=%s AND t.user_id=%s AND t.instance_id=%s
                     AND t.selection_generation=%s AND o.selection_generation=%s
                   ORDER BY t.created_at DESC,t.tool_call_id LIMIT 33""",
                (identity.conversation_id,identity.user_id,identity.instance_id,
                 identity.generation,identity.generation),
            )
            rows=cur.fetchall()
            def public(row):
                return {k:str(v) if k.endswith("_id") and v is not None else v for k,v in row.items()}
            return {"type":"status","latest":public(latest) if latest else None,
                    "operations":[public(row) for row in rows[:32]],"truncated":len(rows)>32}


class AuthenticatedTextApplication:
    """Server-configured provider; one fresh autocommit connection per request."""
    def __init__(self,dsn,gateway,*,diagnostics=None):
        self._dsn=dsn
        self._gateway=gateway
        if diagnostics is not None and type(diagnostics) is not DiagnosticBuffer:
            raise ValueError("invalid diagnostic buffer")
        self._diagnostics=DiagnosticBuffer() if diagnostics is None else diagnostics

    def handle(self,raw):
        """Strict JSON bytes, uniform sanitized failures, no credential logging."""
        if not isinstance(raw,bytes) or len(raw)>MAX_REQUEST_BYTES:
            return {"type":"error","code":"INVALID_REQUEST"}
        try:
            envelope=ApplicationEnvelope.model_validate_json(raw)
        except (ValidationError,ValueError):
            return {"type":"error","code":"INVALID_REQUEST"}
        identity=None
        observed_turn=None
        trace_id=uuid4()

        def observe(code,*,severity=Severity.INFO,outcome=DiagnosticOutcome.SUCCESS,
                    reason=DiagnosticReason.COMPLETED,**refs):
            if identity is not None:
                emit_diagnostic(self._diagnostics,user_id=identity.user_id,
                    instance_id=identity.instance_id,trace_id=trace_id,
                    domain=DiagnosticDomain.APPLICATION,severity=severity,code=code,
                    outcome=outcome,reason=reason,turn_id=observed_turn,**refs)

        def fail(reason,*,severity=Severity.WARNING,outcome=DiagnosticOutcome.REJECTED):
            observe(DiagnosticCode.REQUEST_FAILED,severity=severity,outcome=outcome,reason=reason)
            return {"type":"error","code":reason.value}

        from .restore_startup import external_startup_blockers,startup_blockers
        if external_startup_blockers():
            return {"type":"error","code":"RESTORE_STARTUP_BLOCKED"}
        try:
            with psycopg.connect(self._dsn,autocommit=True) as conn:
                if startup_blockers(conn):
                    return {"type":"error","code":"RESTORE_STARTUP_BLOCKED"}
                request=envelope.request
                # A separately authenticated monotonic withdrawal is safe
                # after selection changes; never mint a conversation actor.
                if request.action=="revoke_inspection":
                    from .inspection_consent import revoke_user_inspection_grant
                    revoked=revoke_user_inspection_grant(conn,envelope.token.get_secret_value(),request)
                    return {"type":"inspection_consent_revoked","grant_id":str(request.grant_id),
                            "replayed":not revoked}
                if request.action in ("goal_admin_preview","goal_admin_approve","goal_admin_receipt",
                                      "goal_admin_list","goal_admin_read","goal_admin_arbitrations"):
                    from .goal_admin import handle_goal_admin
                    return handle_goal_admin(conn,envelope.token.get_secret_value(),request)
                if request.action in ("operational_admin_preview","operational_admin_approve",
                                      "operational_admin_receipt","operational_admin_health","operational_admin_read"):
                    from .operational_admin import handle_operational_admin
                    return handle_operational_admin(conn,envelope.token.get_secret_value(),request)
                if request.action in ("lifecycle_list","lifecycle_preview","lifecycle_approve","lifecycle_receipt"):
                    from .lifecycle_admin import handle_lifecycle
                    return handle_lifecycle(conn,envelope.token.get_secret_value(),request)
                identity=authenticate_application(conn,envelope.token.get_secret_value())
                observe(DiagnosticCode.SESSION_AUTHENTICATED,severity=Severity.DEBUG)
                actor=identity.actor
                if request.action in ("procedure_retry_preview","procedure_retry_apply","procedure_retry_receipt"):
                    from .specialized_retry import preview_procedure_retry,apply_procedure_retry,read_procedure_retry_receipt
                    fn={"procedure_retry_preview":preview_procedure_retry,"procedure_retry_apply":apply_procedure_retry,
                        "procedure_retry_receipt":read_procedure_retry_receipt}[request.action]
                    return fn(conn,identity,request)
                if request.action=="approve_inspection":
                    from .inspection_consent import approve_inspection_grant
                    grant=approve_inspection_grant(conn,envelope.token.get_secret_value(),request)
                    observe(DiagnosticCode.CONSENT_APPROVAL_RECORDED,
                            reason=DiagnosticReason.REPLAYED if grant.replayed else DiagnosticReason.COMPLETED)
                    return {"type":"inspection_consent","grant_id":str(grant.grant_id),
                            "expires_at":grant.expires_at.isoformat(),
                            "revoked":grant.revoked,"replayed":grant.replayed}
                if request.action=="status":
                    response=_status(conn,identity)
                    observe(DiagnosticCode.STATUS_READ,severity=Severity.DEBUG)
                    return response
                if request.action=="presence":
                    result=record_primary_activity(conn,actor,PrimaryActivityCommand(
                        instance_id=identity.instance_id,expected_generation=identity.generation,
                        idempotency_key=_request_key(identity,"presence",request.idempotency_key),
                    ))
                    observe(DiagnosticCode.PRESENCE_RECORDED,event_id=result.event_id,
                            reason=DiagnosticReason.REPLAYED if result.replayed else DiagnosticReason.COMPLETED)
                    return {"type":"presence","presence_revision":result.presence_revision}
                if request.action=="ack":
                    started=monotonic_ns()
                    result=acknowledge_text_delivery(conn,actor,request.response_id)
                    observed_turn=result.turn_id
                    observe(DiagnosticCode.DELIVERY_ACKNOWLEDGED,response_id=result.response_id,
                            duration_ms=(monotonic_ns()-started)//1_000_000,
                            reason=DiagnosticReason.REPLAYED if result.replayed else DiagnosticReason.COMPLETED)
                    return {"type":"ack","response_id":str(result.response_id),"replayed":result.replayed}
                if request.action=="message":
                    _allowed_route(request.text)
                    started=monotonic_ns()
                    entered=ingest_text(conn,actor,TextInputCommand(
                        conversation_id=identity.conversation_id,instance_id=identity.instance_id,
                        expected_generation=identity.generation,
                        idempotency_key=_request_key(identity,"message",request.idempotency_key),
                        text=request.text,
                    ))
                    turn_id=entered.turn_id
                    observed_turn=turn_id
                    observe(DiagnosticCode.TURN_ADMITTED,event_id=entered.event_id,
                            duration_ms=(monotonic_ns()-started)//1_000_000,
                            reason=DiagnosticReason.REPLAYED if entered.replayed else DiagnosticReason.COMPLETED)
                else:
                    turn_id=request.turn_id
                started=monotonic_ns()
                with conn.transaction():
                    with conn.cursor(row_factory=dict_row) as cur:
                        _scope(cur,identity)
                        item=_turn(cur,identity,turn_id)
                        _allowed_route(item["input_text"])
                observed_turn=turn_id
                observe(DiagnosticCode.TURN_VALIDATED,severity=Severity.DEBUG,
                        duration_ms=(monotonic_ns()-started)//1_000_000)
                # No credential/session lock or transaction over provider work.
                span=DiagnosticSpan(self._diagnostics,identity.user_id,identity.instance_id,trace_id,turn_id)
                reply=respond_to_user_text(conn,actor,turn_id,self._gateway,diagnostic_span=span)
                started=monotonic_ns()
                response=_offer(conn,identity,reply)
                observe(DiagnosticCode.RESPONSE_OFFERED,response_id=reply.response_id,
                        duration_ms=(monotonic_ns()-started)//1_000_000,
                        reason=DiagnosticReason.REPLAYED if reply.replayed else DiagnosticReason.COMPLETED)
                return response
        except (PermissionDenied,StaleSelection):
            return fail(DiagnosticReason.NOT_AUTHORIZED)
        except InvalidatedResponse:
            return fail(DiagnosticReason.STALE_EVIDENCE)
        except StaleConversation:
            return fail(DiagnosticReason.STALE)
        except (IdempotencyConflict,VersionConflict):
            return fail(DiagnosticReason.CONFLICT)
        except ModelUnavailable as exc:
            from .model_failure_details import public_model_failure
            result=fail(DiagnosticReason.MODEL_UNAVAILABLE,severity=Severity.ERROR,
                        outcome=DiagnosticOutcome.FAILED)
            detail=public_model_failure(exc)
            if detail is not None:
                result["detail"]=detail
            return result
        except (ValidationError,ValueError):
            return fail(DiagnosticReason.INVALID_REQUEST)
        except Exception:
            # Never serialize SQL/provider diagnostics, input or token.
            return fail(DiagnosticReason.INTERNAL_ERROR,severity=Severity.ERROR,
                        outcome=DiagnosticOutcome.FAILED)


def serve_jsonl(application,reader,writer):
    """Binary local confidential stdin/stdout adapter, no network listener.

    Terminate on an oversized line rather than reading an unbounded body.
    Caller must provide a private channel; no request echo or auto delivery.
    """
    while True:
        line=reader.readline(MAX_REQUEST_BYTES+1)
        if not line:
            return
        response=application.handle(line)
        writer.write((json.dumps(response,ensure_ascii=True,separators=(",",":"))+"\n").encode("utf-8"))
        writer.flush()
        if len(line)>MAX_REQUEST_BYTES:
            return


def main():
    """Operator-owned process configuration; never accept credentials in argv."""
    import os
    import sys
    from .runtime_model_routing import configured_gateway,registry_mode_enabled
    dsn=os.environ.get("PERSONA_APPLICATION_DSN")
    model=os.environ.get("PERSONA_APPLICATION_MODEL")
    try:
        registry=registry_mode_enabled()
    except ValueError:
        sys.stderr.write("Invalid model routing mode.\n")
        return 2
    if not dsn or (not registry and not model):
        # Do not echo environment values or provider configuration.
        sys.stderr.write("Application operator configuration is missing.\n")
        return 2
    try:
        from .restore_startup import require_service_startup
        require_service_startup(dsn)
        gateway=configured_gateway(model,registry=registry,legacy_workload="CONVERSATION",
            base_url=os.environ.get("PERSONA_APPLICATION_MODEL_URL","http://127.0.0.1:11434"))
        # Explicit operator opt-in, one scope; never a client-provided actor.
        collection_user=os.environ.get("PERSONA_DIAGNOSTIC_COLLECTION_USER_ID")
        collection_instance=os.environ.get("PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID")
        if bool(collection_user)!=bool(collection_instance):
            sys.stderr.write("Diagnostic collection requires both scope identifiers.\n")
            return 2
        from .diagnostics import Severity
        level=Severity[os.environ.get("PERSONA_DIAGNOSTIC_LEVEL","INFO").upper()]
        buffer=DiagnosticBuffer(minimum_level=level)
        app=AuthenticatedTextApplication(dsn,gateway,diagnostics=buffer)
        if collection_user:
            from uuid import UUID
            from .diagnostic_maintenance import DiagnosticMaintenance
            with DiagnosticMaintenance(dsn,buffer,UUID(collection_user),UUID(collection_instance),
                    report=lambda message:sys.stderr.write(message+"\n")):
                serve_jsonl(app,sys.stdin.buffer,sys.stdout.buffer)
        else:
            serve_jsonl(app,sys.stdin.buffer,sys.stdout.buffer)
    except Exception:
        sys.stderr.write("Application transport terminated.\n")
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
