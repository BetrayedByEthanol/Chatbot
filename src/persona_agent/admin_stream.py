"""ADM-1B: bounded read-only WebSocket over the existing diagnostic tail."""
import asyncio
import json
import re
from typing import Literal
from uuid import UUID
from datetime import datetime

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .diagnostic_collection import tail_collected_diagnostics
from .diagnostics import DiagnosticCode, DiagnosticDomain, DiagnosticOutcome, DiagnosticReason, Severity
from .local_admin_core import _connect
from .runtime import PermissionDenied

PAGE_SIZE = 64
MAX_STREAMS = 8
POLL_SECONDS = 2.0
ACK_SECONDS = 10.0
SEND_SECONDS = 3.0
MAX_FRAME = 256
CURSOR = re.compile(r"(?:0|[1-9][0-9]{0,18})")
MAX_CURSOR = 2**63 - 1


class DiagnosticRow(BaseModel):
    # Explicit public metadata allowlist; never forward arbitrary row fields.
    model_config = ConfigDict(extra="forbid")
    collection_sequence: str
    record_id: UUID
    trace_id: UUID
    recorded_at: datetime
    severity: Severity
    domain: DiagnosticDomain
    code: DiagnosticCode
    outcome: DiagnosticOutcome
    reason: DiagnosticReason
    turn_id: UUID | None
    operation_id: UUID | None
    duration_ms: int | None


class DiagnosticFrame(BaseModel):
    type: Literal["diagnostics"] = "diagnostics"
    instance_id: UUID
    records: list[DiagnosticRow] = Field(max_length=PAGE_SIZE)
    next_after: str
    high_watermark: str
    has_more: bool
    unavailable_collected: str


def _cursor(value):
    if not isinstance(value, str) or not CURSOR.fullmatch(value) or int(value) > MAX_CURSOR:
        raise ValueError("invalid cursor")
    return int(value)


def _read_frame(message, kind):
    if message.get("type") == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))
    raw = message.get("text")
    if not isinstance(raw, str) or len(raw) > MAX_FRAME:
        raise ValueError("invalid frame")
    data = json.loads(raw)
    if type(data) is not dict or set(data) != {"type", "after"} or data["type"] != kind:
        raise ValueError("invalid frame")
    return _cursor(data["after"])


def _page(dsn, credential, instance_id, after):
    with _connect(dsn) as conn:
        return tail_collected_diagnostics(conn, credential, instance_id,
                                          after=after, limit=PAGE_SIZE, live_bound_consent=True)


def _public(page, instance_id, after):
    if not (after <= page.next_after <= page.high_watermark <= MAX_CURSOR
            and 0 <= page.unavailable_collected <= page.next_after-after
            and len(page.records) <= PAGE_SIZE):
        raise ValueError("invalid owner page")
    records = []
    previous = after
    for row in page.records:
        sequence = row["collection_sequence"]
        if not previous < sequence <= page.next_after:
            raise ValueError("invalid owner sequence")
        previous = sequence
        records.append(DiagnosticRow.model_validate({
            **{key: row[key] for key in DiagnosticRow.model_fields if key != "collection_sequence"},
            "collection_sequence": str(sequence),
        }))
    return DiagnosticFrame(instance_id=instance_id, records=records,
        next_after=str(page.next_after), high_watermark=str(page.high_watermark),
        has_more=page.has_more, unavailable_collected=str(page.unavailable_collected))


def install_diagnostic_stream(app, *, prefix, host, origin, cookie, sessions,
                              authenticate, dsn, instance_id):
    """No new collection or execution authority; one outstanding page per stream."""
    active = set()

    async def close(socket, code):
        try:
            await asyncio.wait_for(socket.close(code=code), SEND_SECONDS)
        except (RuntimeError, WebSocketDisconnect, TimeoutError, OSError):
            pass

    @app.websocket(prefix + "/diagnostics/live")
    async def live(socket: WebSocket):
        if (socket.headers.getlist("host") != [host]
                or socket.headers.getlist("origin") != [origin]
                or socket.url.query or socket.headers.get("sec-websocket-protocol")):
            await close(socket, 4403)
            return
        token = socket.cookies.get(cookie)
        try:
            session = sessions.get(token,"inspection")
            if session.kind != "inspection":
                raise HTTPException(403)
        except HTTPException:
            await close(socket, 4403)
            return
        # The set is event-loop-local; admission is synchronous before any await.
        if len(active) >= MAX_STREAMS or session.nonce in active:
            await close(socket, 4429)
            return
        active.add(session.nonce)

        def still_live():
            if sessions.get(token,"inspection") is not session:
                raise HTTPException(403)

        async def receive(kind):
            message = await asyncio.wait_for(socket.receive(), ACK_SECONDS)
            return _read_frame(message, kind)

        try:
            await run_in_threadpool(authenticate, "inspection", session.credential)
            still_live()
            await socket.accept()
            after = await receive("subscribe")
            while True:
                still_live()
                # Real owner guard checks the current scoped inspection bearer
                # on every poll; no cached identity, transaction or runtime lock
                # is held while sending or waiting on the browser.
                try:
                    page = await run_in_threadpool(_page, dsn, session.credential, instance_id, after)
                except ValueError:
                    # Owner rejects a cursor beyond the current watermark.
                    await close(socket, 4409)
                    return
                still_live()
                frame = _public(page, instance_id, after)
                await asyncio.wait_for(socket.send_text(frame.model_dump_json()), SEND_SECONDS)
                acknowledged = await receive("ack")
                if acknowledged != page.next_after:
                    raise ValueError("incorrect acknowledgement")
                after = acknowledged
                # A page is the only buffered data. Even a backlog is paced.
                await asyncio.sleep(POLL_SECONDS)
        except (PermissionDenied, HTTPException) as exc:
            code = 1013 if isinstance(exc, HTTPException) and exc.status_code == 503 else 4403
            await close(socket, code)
        except WebSocketDisconnect:
            pass
        except (ValueError, ValidationError):
            await close(socket, 4400)
        except TimeoutError:
            await close(socket, 4408)
        except asyncio.CancelledError:
            raise
        except Exception:
            # No exception/SQL/credential payload sent to the browser.
            await close(socket, 1013)
        finally:
            active.discard(session.nonce)
