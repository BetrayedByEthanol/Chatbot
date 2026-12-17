"""ADM-1A: loopback-only browser adapter; no runtime, issuer or owner authority."""
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import hashlib
import hmac
import re
import secrets
from threading import Lock, BoundedSemaphore
from time import monotonic
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, ValidationError
import psycopg

from .application_auth import authenticate_application
from .inspection import InspectionAction, check_inspection_access, inspect_instance
from .local_admin_core import _connect
from .local_transport import application_request, LocalUnavailable
from .operational_admin_contracts import RenamePersonaChange
from .runtime import PermissionDenied, StaleSelection

PREFIX = "/api/v1/admin"
COOKIE = "persona_admin_session"
SESSION_SECONDS = 900
LOCAL_ADMIN_SECONDS = 8 * 3600
MAX_SESSIONS = 32
MAX_BODY = 16384
HEX = r"^[0-9a-f]{64}$"
SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Login(Contract):
    kind: Literal["inspection", "application", "operator", "lifecycle", "configuration", "admin"]
    credential: SecretStr = Field(min_length=43, max_length=47)


class SessionView(Contract):
    kind: Literal["inspection", "application", "operator", "lifecycle", "configuration", "admin"]
    instance_id: UUID | None


class InstanceView(Contract):
    instance_id: UUID
    user_id: UUID
    persona_id: UUID
    version: int
    mode: str
    generation: int | None
    background_epoch: int | None
    presence_revision: int | None


class RenamePreview(Contract):
    request_id: UUID
    change: RenamePersonaChange


class RenameTarget(Contract):
    target_id: UUID
    label: str | None
    version: int
    status: Literal["CONFIGURED"]


class PreviewView(Contract):
    type: Literal["operational_admin_preview"]
    request_id: UUID
    instance_id: UUID
    generation: int
    change: RenamePersonaChange
    target: RenameTarget
    approval_sha256: str = Field(pattern=HEX)
    expires_at: datetime
    status: Literal["PENDING"]
    expected_version_matches: StrictBool
    owner_validation: Literal["PENDING_APPROVAL"]
    execution_authorized: Literal[False]
    semantics: str
    preview_binding: str = Field(pattern=HEX)


class ReceiptView(Contract):
    type: Literal["operational_admin_receipt"]
    request_id: UUID
    action: Literal["RENAME_PERSONA"]
    target_id: UUID
    result_version: int
    result_status: str
    current_version: int
    current_status: str
    event_id: UUID
    approved_at: datetime
    approval_source: Literal["AUTHENTICATED_APPLICATION"]
    replayed: StrictBool
    execution_authorized: Literal[False]
    operation_stop_confirmed: Literal[False]


class PendingReceipt(Contract):
    type: Literal["operational_admin_receipt"]
    request_id: UUID
    status: Literal["PENDING", "EXPIRED"]
    execution_authorized: Literal[False]


class ReceiptRequest(Contract):
    request_id: UUID
    approval_sha256: str = Field(pattern=HEX)
    preview_binding: str = Field(pattern=HEX)


class ApproveRequest(ReceiptRequest):
    confirmed: StrictBool


@dataclass(frozen=True)
class _Session:
    kind: str
    credential: str = field(repr=False)
    expires: float
    nonce: str = field(repr=False)
    instance_id: UUID | None = None
    used_probes: set[UUID] = field(default_factory=set, repr=False, compare=False)
    delegates: dict = field(default_factory=dict, repr=False, compare=False)
    recovery_lock: Lock = field(default_factory=Lock, repr=False, compare=False)


class _Sessions:
    """Bounded process-local browser handles, not new domain credentials."""
    def __init__(self):
        self._lock = Lock()
        self._items = {}

    def _prune(self):
        now = monotonic()
        for key in list(self._items):
            if self._items[key].expires <= now:
                del self._items[key]

    @staticmethod
    def _key(token):
        if not isinstance(token, str) or not SESSION_TOKEN.fullmatch(token):
            return None
        return hashlib.sha256(token.encode("ascii")).hexdigest()

    def create(self, kind, credential, previous, instance_id=None, *, credentials=None):
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._prune()
            self._items.pop(self._key(previous), None)
            if len(self._items) >= MAX_SESSIONS:
                raise HTTPException(503, "SESSION_CAPACITY")
            expiry = monotonic() + (LOCAL_ADMIN_SECONDS if kind=="admin" else SESSION_SECONDS)
            delegates = {role:_Session(role, bearer, expiry, secrets.token_hex(32), instance_id)
                         for role,bearer in (credentials or {}).items()}
            self._items[self._key(token)] = _Session(
                kind, credential, expiry, secrets.token_hex(32), instance_id, delegates=delegates)
        return token

    def _lookup(self, token, kind=None):
        session = self._items.get(self._key(token))
        if session is None:
            raise HTTPException(401, "SESSION_REQUIRED")
        if session.kind=="admin" and kind is not None:
            if kind not in session.delegates:
                raise HTTPException(409, "SCOPED_AUTHORITY_UNAVAILABLE")
            return session.delegates[kind]
        return session

    def get(self, token, kind=None):
        with self._lock:
            self._prune()
            return self._lookup(token,kind)

    def install_application(self,token,source,credential):
        # A concurrent logout, expiry or relogin must not restore authority
        # on a different browser handle. Never extend the original lifetime.
        with self._lock:
            self._prune()
            if self._lookup(token) is not source or source.kind!="admin":
                raise HTTPException(401,"SESSION_REQUIRED")
            if "application" not in source.delegates:
                source.delegates["application"]=_Session("application",credential,source.expires,
                    secrets.token_hex(32),source.instance_id)
            return source.delegates["application"]

    def adopt_successor(self, token, source, credential, instance_id):
        # A concurrent logout/relogin must not restore a removed browser handle.
        # Keep the existing browser lifetime; invalidate all source previews.
        with self._lock:
            self._prune()
            key = self._key(token)
            if self._items.get(key) is not source:
                return False
            self._items[key] = _Session(source.kind, credential, source.expires,
                                        secrets.token_hex(32), instance_id)
            return True

    def consume_probe(self, token, source, request_id):
        # A paid/synthetic invocation is a one-use explicit approval, not
        # a retryable mutation. Bound per-session state; no eviction/replay.
        with self._lock:
            self._prune()
            if self._lookup(token,source.kind) is not source:
                raise HTTPException(401, "SESSION_REQUIRED")
            if request_id in source.used_probes:
                raise HTTPException(409, "PROBE_ALREADY_USED")
            if len(source.used_probes) >= 32:
                raise HTTPException(429, "PROBE_SESSION_LIMIT")
            source.used_probes.add(request_id)

    def remove(self, token):
        with self._lock:
            self._items.pop(self._key(token), None)


def create_admin_api(*, dsn: str, directory, instance_id: UUID | None, port: int = 8765,
                     dashboard_dir: Path | None = None,
                     runtime_controller=None, operator_digest: bytes | None = None,
                     credential_admin=None, configuration_digest: bytes | None = None,
                     evaluation_controller=None, unified_issuer=None, deployment=None,
                     unified_application_issuer=None) -> FastAPI:
    """Trusted host configuration only. Serve on 127.0.0.1, one process, no proxy.

    No general issuance routes, CLI parsing or global configuration authority.
    Only an explicitly trusted managed launcher may supply a unified issuer.
    Runtime command requests still go through the existing same-UID socket.
    """
    if ((type(instance_id) is not UUID and not (instance_id is None and runtime_controller is not None))
            or type(port) is not int or not 1 <= port <= 65535
            or ((runtime_controller is None) != (operator_digest is None))
            or (operator_digest is not None and (type(operator_digest) is not bytes or len(operator_digest) != 32))
            or (evaluation_controller is not None and runtime_controller is None)
            or ((credential_admin is None) != (configuration_digest is None))
            or (configuration_digest is not None and (type(configuration_digest) is not bytes or len(configuration_digest) != 32))
            or (configuration_digest is not None and configuration_digest == operator_digest)
            or (unified_issuer is not None and (not callable(unified_issuer) or runtime_controller is None
                or credential_admin is None or instance_id is None
                or credential_admin.authority.instance_id != instance_id))
            or (deployment is not None and unified_issuer is None)
            or (unified_application_issuer is not None and
                (unified_issuer is None or not callable(unified_application_issuer)))):
        raise ValueError("invalid trusted admin API configuration")
    host = f"127.0.0.1:{port}"
    origin = f"http://{host}"
    sessions = _Sessions()
    binding_key = secrets.token_bytes(32)
    app = FastAPI(title="Persona local administration", docs_url=None,
                  redoc_url=None, openapi_url=None)

    def error(status, code):
        return JSONResponse(status_code=status, content={"detail": code},
                            headers={"Cache-Control": "no-store"})

    @app.exception_handler(RequestValidationError)
    def invalid_request(request, exc):
        return error(422, "INVALID_REQUEST")

    @app.middleware("http")
    async def browser_boundary(request: Request, call_next):
        # Exact Host blocks DNS rebinding; Origin is required for every mutation,
        # including login/logout. Never enable CORS or trust forwarded headers.
        if request.headers.getlist("host") != [host]:
            return error(403, "HOST_DENIED")
        origins = request.headers.getlist("origin")
        if origins and origins != [origin]:
            return error(403, "ORIGIN_DENIED")
        if request.url.query:
            return error(400, "QUERY_NOT_SUPPORTED")
        if request.method not in ("GET", "POST"):
            return error(405, "METHOD_DENIED")
        if request.method == "POST":
            if origins != [origin]:
                return error(403, "ORIGIN_REQUIRED")
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
                return error(415, "JSON_REQUIRED")
            sizes = request.headers.getlist("content-length")
            if (len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,6}", sizes[0])
                    or int(sizes[0]) > MAX_BODY or request.headers.get("transfer-encoding")):
                return error(413, "BODY_LIMIT")
            # Verify actual size too, before parsing. Starlette caches body for
            # downstream parsing in supported FastAPI/Starlette versions.
            try:
                received = 0
                chunks = []
                async for chunk in request.stream():
                    received += len(chunk)
                    if received > MAX_BODY or received > int(sizes[0]):
                        return error(413, "BODY_LIMIT")
                    chunks.append(chunk)
                if received != int(sizes[0]):
                    return error(400, "INVALID_REQUEST")
                request._body = b"".join(chunks)
            except Exception:
                return error(400, "INVALID_REQUEST")
        try:
            response = await call_next(request)
        except Exception:
            # No exception text, validation input, raw owner or provider payload.
            return error(503, "ADMIN_UNAVAILABLE")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            f"connect-src 'self' ws://{host}; img-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        return response

    def owner_request(credential, payload):
        try:
            result = application_request(directory, credential, payload, timeout=30)
        except (OSError, LocalUnavailable, ValueError):
            raise HTTPException(503, "ADMIN_UNAVAILABLE") from None
        if result.get("type") == "error":
            code = result.get("code")
            status = {"NOT_AUTHORIZED": 403, "CONFLICT": 409, "STALE": 409,
                      "STALE_EVIDENCE": 409, "INVALID_REQUEST": 422}.get(code, 503)
            raise HTTPException(status, {
                403: "NOT_AUTHORIZED", 409: "CONFLICT", 422: "INVALID_REQUEST",
                503: "ADMIN_UNAVAILABLE"}[status])
        return result

    def lifecycle_list(credential, expected_instance, after=None):
        from .admin_lifecycle_http import LifecycleList
        result = LifecycleList.model_validate(owner_request(credential, {
            "action": "lifecycle_list", "limit": 50,
            "after_instance": str(after) if after is not None else None}))
        if result.instance_id != expected_instance:
            raise HTTPException(403, "NOT_AUTHORIZED")
        return result

    def authenticate(kind, credential):
        if kind in ("operator", "configuration", "admin"):
            digest = operator_digest if kind in ("operator","admin") else configuration_digest
            if (digest is None or not SESSION_TOKEN.fullmatch(credential)
                    or not hmac.compare_digest(hashlib.sha256(credential.encode("ascii")).digest(), digest)):
                raise HTTPException(403, "NOT_AUTHORIZED")
            return None
        if instance_id is None or not dsn:
            raise HTTPException(503, "INSPECTION_NOT_CONFIGURED")
        if kind == "lifecycle":
            return lifecycle_list(credential, instance_id)
        try:
            with _connect(dsn) as conn:
                if kind == "inspection":
                    identity = check_inspection_access(
                        conn, credential, instance_id, InspectionAction.READ_METADATA)
                else:
                    identity = authenticate_application(conn, credential)
                if identity.instance_id != instance_id:
                    raise PermissionDenied("scope mismatch")
                return identity
        except (PermissionDenied, StaleSelection):
            raise HTTPException(403, "NOT_AUTHORIZED") from None
        except (psycopg.Error, OSError):
            raise HTTPException(503, "ADMIN_UNAVAILABLE") from None

    def session_for(request, kind):
        token=request.cookies.get(COOKIE)
        try:
            session=sessions.get(token,kind)
        except HTTPException as exc:
            if (exc.status_code!=409 or kind!="application"
                    or unified_application_issuer is None):
                raise
            # A selected Background recovery bearer is never promoted.
            # Only a separate owner-issued Foreground credential can restore
            # ordinary controls, on explicit use of an application endpoint.
            source=sessions.get(token)
            if source.kind!="admin" or "lifecycle" not in source.delegates:
                raise
            with source.recovery_lock:
                if sessions.get(token) is not source:
                    raise HTTPException(401,"SESSION_REQUIRED")
                if "application" in source.delegates:
                    return sessions.get(token,kind)
                ttl=int(source.expires-monotonic())
                if ttl<1:
                    raise HTTPException(401,"SESSION_REQUIRED")
                try:
                    from .lifecycle_admin import authenticate_lifecycle_session
                    with _connect(dsn) as conn:
                        identity=authenticate_lifecycle_session(conn,source.delegates["lifecycle"].credential)
                        if identity.instance_id!=instance_id:
                            raise PermissionDenied("scope mismatch")
                    credential=unified_application_issuer(ttl,identity.generation)
                    authenticate("application",credential)
                except (PermissionDenied,StaleSelection,ValueError,psycopg.Error,OSError,HTTPException):
                    raise HTTPException(409,"SCOPED_AUTHORITY_UNAVAILABLE") from None
                return sessions.install_application(token,source,credential)
        if session.kind != kind:
            raise HTTPException(403, "WRONG_AUTHORITY")
        return session

    def binding(session, request_id, digest):
        return hmac.new(binding_key, f"{session.nonce}:{request_id}:{digest}".encode("ascii"),
                        hashlib.sha256).hexdigest()

    def require_binding(session, body):
        if not hmac.compare_digest(binding(session, body.request_id, body.approval_sha256),
                                   body.preview_binding):
            raise HTTPException(403, "PREVIEW_REQUIRED")

    def send(session, payload):
        # Precheck configured scope using actual application identity. The
        # application host reauthenticates and owner fences again at commit.
        authenticate("application", session.credential)
        return owner_request(session.credential, payload)

    def receipt(result, request_id):
        # The owner may return only the status for a not-yet-approved request.
        try:
            value = (PendingReceipt.model_validate(result) if "status" in result
                     else ReceiptView.model_validate(result))
        except ValidationError:
            raise HTTPException(503, "INVALID_OWNER_RESPONSE") from None
        if value.request_id != request_id or (
                isinstance(value, ReceiptView) and value.target_id != instance_id):
            raise HTTPException(503, "INVALID_OWNER_RESPONSE")
        return value

    @app.get(PREFIX + "/admin-mode")
    def admin_mode():
        return {"unified":unified_issuer is not None}

    @app.post(PREFIX + "/session", response_model=SessionView)
    def login(body: Login, request: Request, response: Response):
        if (body.kind=="admin") != (unified_issuer is not None):
            raise HTTPException(403,"WRONG_AUTHORITY")
        credential = body.credential.get_secret_value()
        authenticate(body.kind, credential)
        if body.kind=="admin":
            # The trusted managed launcher supplies only owner-issued scoped
            # bearers. No identity or authority can be chosen by the browser.
            try:
                issued=unified_issuer(LOCAL_ADMIN_SECONDS)
                inspection=issued["inspection"]
                application=issued.get("application")
                lifecycle=issued.get("lifecycle",application)
                authenticate("inspection",inspection)
                if application is not None:
                    authenticate("application",application)
                if lifecycle is not None and lifecycle!=application:
                    from .lifecycle_admin import authenticate_lifecycle_session
                    with _connect(dsn) as conn:
                        identity=authenticate_lifecycle_session(conn,lifecycle)
                        if identity.instance_id!=instance_id or not identity.lifecycle_only:
                            raise PermissionDenied("invalid recovery scope")
            except Exception:
                raise HTTPException(503,"SCOPED_AUTHORITY_UNAVAILABLE") from None
            delegates={"operator":"","configuration":"","inspection":inspection}
            if lifecycle is not None:
                delegates["lifecycle"]=lifecycle
            if application is not None:
                delegates["application"]=application
            token=sessions.create("admin","",request.cookies.get(COOKIE),instance_id,credentials=delegates)
            response.set_cookie(COOKIE,token,httponly=True,samesite="strict",path=PREFIX)
            return SessionView(kind="admin",instance_id=instance_id)
        local_authority = body.kind in ("operator", "configuration")
        scope = (None if body.kind == "operator" else credential_admin.authority.instance_id
                 if body.kind == "configuration" else instance_id)
        token = sessions.create(body.kind, "" if local_authority else credential,
                                request.cookies.get(COOKIE), scope)
        # HTTP loopback only; Secure is intentionally not set on this HTTP origin.
        # Session cookie (no Expires/Max-Age), not the original owner bearer.
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path=PREFIX)
        return SessionView(kind=body.kind, instance_id=scope)

    @app.get(PREFIX + "/session", response_model=SessionView)
    def current_session(request: Request):
        session = sessions.get(request.cookies.get(COOKIE))
        if session.kind == "lifecycle":
            lifecycle_list(session.credential, session.instance_id)
        elif session.kind not in ("operator", "configuration", "admin"):
            authenticate(session.kind, session.credential)
        return SessionView(kind=session.kind, instance_id=session.instance_id)

    @app.post(PREFIX + "/logout", status_code=204)
    def logout(request: Request, response: Response):
        sessions.remove(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path=PREFIX, httponly=True, samesite="strict")
        return None

    @app.get(PREFIX + "/instances/{target_id}", response_model=InstanceView)
    def instance(target_id: UUID, request: Request):
        session = session_for(request, "inspection")
        if target_id != instance_id:
            raise HTTPException(403, "NOT_AUTHORIZED")
        try:
            with _connect(dsn) as conn:
                # The guarded owner read revalidates the live credential and
                # records its own audit. No cached identity is used as a grant.
                data = inspect_instance(conn, session.credential, instance_id)
                return InstanceView.model_validate(data, from_attributes=True)
        except PermissionDenied:
            raise HTTPException(403, "NOT_AUTHORIZED") from None

    from .admin_turns import PageRequest as TurnPageRequest, TurnPage, TurnTimeline, read_turn_access, read_turn_page, read_turn_timeline

    turn_reads = BoundedSemaphore(4)

    def turn_read(request, callback, *args, model_configuration=False):
        session = session_for(request, "inspection")
        kwargs={}
        if model_configuration and unified_issuer is not None:
            # Model identifiers are configuration metadata, not available to
            # standalone inspection credentials. Require the existing second
            # delegate, then bind it to the inspected user inside the read.
            session_for(request,"configuration")
            kwargs["configuration_user_id"]=credential_admin.authority.user_id
        if not turn_reads.acquire(blocking=False):
            raise HTTPException(429, "INSPECTION_CAPACITY")
        try:
            with _connect(dsn) as conn:
                # The actual scoped inspection read rechecks the bearer and
                # any bound consent, and writes its existing access audit.
                value = callback(conn, session.credential, instance_id, *args, **kwargs)
            # Do not publish a result to a superseded browser handle.
            if sessions.get(request.cookies.get(COOKIE),session.kind) is not session:
                raise HTTPException(401, "SESSION_REQUIRED")
            return value
        except PermissionDenied:
            raise HTTPException(403, "NOT_AUTHORIZED") from None
        except ValueError:
            raise HTTPException(422, "INVALID_REQUEST") from None
        except (psycopg.Error, OSError):
            raise HTTPException(503, "INSPECTION_UNAVAILABLE") from None
        finally:
            turn_reads.release()

    @app.get(PREFIX + "/turns/access")
    def turn_access(request: Request):
        return turn_read(request, read_turn_access)

    @app.post(PREFIX + "/turns/page", response_model=TurnPage)
    def turn_page(body: TurnPageRequest, request: Request):
        return turn_read(request, read_turn_page, body)

    @app.get(PREFIX + "/turns/{turn_id}/timeline", response_model=TurnTimeline)
    def turn_timeline(turn_id: UUID, request: Request):
        return turn_read(request, read_turn_timeline, turn_id, model_configuration=True)

    from .admin_context import ContextView, CandidateContent, read_context_view, read_candidate_content

    @app.get(PREFIX + "/turns/{turn_id}/context", response_model=ContextView)
    def turn_context(turn_id: UUID, request: Request):
        return turn_read(request, read_context_view, turn_id)

    @app.get(PREFIX + "/turns/{turn_id}/candidates/{record_id}", response_model=CandidateContent)
    def turn_candidate(turn_id: UUID, record_id: UUID, request: Request):
        return turn_read(request, read_candidate_content, turn_id, record_id)

    from .admin_execution import (QueueRequest, QueuePage, OperationDetail, Overview,
        AlignmentRequest, Alignment, BudgetRequest, Budgets, read_queue, read_operation,
        read_overview, read_alignment, read_budgets)

    @app.get(PREFIX + "/execution/overview", response_model=Overview)
    def execution_overview(request: Request):
        return turn_read(request, read_overview)

    @app.post(PREFIX + "/execution/queue", response_model=QueuePage)
    def execution_queue(body: QueueRequest, request: Request):
        return turn_read(request, read_queue, body)

    @app.get(PREFIX + "/execution/operations/{operation_id}", response_model=OperationDetail)
    def execution_operation(operation_id: UUID, request: Request):
        return turn_read(request, read_operation, operation_id, model_configuration=True)

    @app.post(PREFIX + "/execution/alignment", response_model=Alignment)
    def execution_alignment(body: AlignmentRequest, request: Request):
        return turn_read(request, read_alignment, body)

    @app.post(PREFIX + "/execution/budgets", response_model=Budgets)
    def execution_budgets(body: BudgetRequest, request: Request):
        return turn_read(request, read_budgets, body)

    from .admin_execution_monitor import Monitor, read_monitor
    from . import admin_execution_actions as actions

    from . import admin_persona_state as persona_state

    @app.post(PREFIX + "/persona-state/history", response_model=persona_state.HistoryPage)
    def persona_history(body: persona_state.HistoryRequest, request: Request):
        return turn_read(request, persona_state.read_history, body)

    @app.post(PREFIX + "/persona-state/reflections", response_model=persona_state.ReflectionPage)
    def persona_reflections(body: persona_state.ReflectionRequest, request: Request):
        return turn_read(request, persona_state.read_reflections, body)

    @app.post(PREFIX + "/persona-state/access", response_model=persona_state.Access)
    def persona_private_access(body: persona_state.AccessRequest, request: Request):
        return turn_read(request, persona_state.check_private_display, body)

    @app.get(PREFIX + "/persona-state/affect", response_model=persona_state.AffectView)
    def persona_affect(request: Request):
        return turn_read(request, persona_state.read_affect)

    @app.get(PREFIX + "/persona-state/relationship", response_model=persona_state.RelationshipView)
    def persona_relationship(request: Request):
        return turn_read(request, persona_state.read_relationship)

    @app.post(PREFIX + "/persona-state/reflections/private", response_model=persona_state.PrivateReflectionPage)
    def persona_private_reflections(body: persona_state.ReflectionRequest, request: Request):
        return turn_read(request, persona_state.read_private_reflections, body)

    from . import admin_memory_workflow as archive

    @app.post(PREFIX + "/memory-workflow/page", response_model=archive.BrowsePage)
    def archive_page(body: archive.BrowseRequest, request: Request):
        return turn_read(request, archive.read_page, body)

    @app.post(PREFIX + "/memory-workflow/private", response_model=archive.BrowsePage)
    def archive_private(body: archive.BrowseRequest, request: Request):
        return turn_read(request, archive.read_private_page, body)

    @app.post(PREFIX + "/memory-workflow/access", response_model=persona_state.Access)
    def archive_access(body: archive.ArchiveAccessRequest, request: Request):
        return turn_read(request, archive.check_archive_access, body)

    @app.post(PREFIX + "/memory-workflow/goal", response_model=archive.GoalDetail)
    def archive_goal(body: archive.GoalRequest, request: Request):
        return turn_read(request, archive.read_goal, body)

    @app.post(PREFIX + "/memory-workflow/run", response_model=archive.RunDetail)
    def archive_run(body: archive.RunRequest, request: Request):
        return turn_read(request, archive.read_run, body)

    @app.post(PREFIX + "/memory-workflow/run/private", response_model=archive.RunDetail)
    def archive_private_run(body: archive.RunRequest, request: Request):
        return turn_read(request, archive.read_private_run, body)

    @app.post(PREFIX + "/memory-workflow/versions", response_model=archive.VersionsPage)
    def archive_versions(body: archive.VersionsRequest, request: Request):
        return turn_read(request, archive.read_versions, body)

    from . import admin_diagnostic_logs as logs

    @app.post(PREFIX + "/diagnostics/page", response_model=logs.LogPage)
    def diagnostic_page(body: logs.LogQuery, request: Request):
        return turn_read(request, logs.read_logs, body)

    @app.post(PREFIX + "/diagnostics/export", response_model=logs.Export)
    def diagnostic_export(body: logs.ExportRequest, request: Request):
        session_for(request, "inspection")
        if body.confirmed is not True:
            raise HTTPException(403, "CONFIRMATION_REQUIRED")
        return turn_read(request, logs.export_logs, body.query)

    @app.post(PREFIX + "/diagnostics/failures", response_model=logs.FailurePage)
    def diagnostic_failures(body: logs.FailureQuery, request: Request):
        return turn_read(request, logs.read_failures, body)

    @app.get(PREFIX + "/execution/monitor", response_model=Monitor)
    def execution_monitor(request: Request):
        return turn_read(request, read_monitor)

    action_calls = BoundedSemaphore(2)

    def action_call(request, payload, project):
        session = session_for(request, "application")
        if not action_calls.acquire(blocking=False):
            raise HTTPException(429, "ADMIN_CAPACITY")
        try:
            raw = send(session, payload(session))
            if sessions.get(request.cookies.get(COOKIE),session.kind) is not session:
                raise HTTPException(401, "SESSION_REQUIRED")
            try:
                return project(raw, session)
            except (ValueError, KeyError, TypeError):
                raise HTTPException(503, "INVALID_OWNER_RESPONSE") from None
        finally:
            action_calls.release()

    @app.post(PREFIX + "/execution/actions/target", response_model=actions.Target)
    def execution_target(body: actions.TargetRequest, request: Request):
        def project(raw, session):
            if (raw.get("type") != "operational_admin_target" or raw.get("kind") != body.kind
                    or raw.get("execution_authorized") is not False):
                raise ValueError("unexpected owner target")
            return actions.target_projection(raw["target"], body.kind, body.target_id)
        return action_call(request, lambda session: {"action":"operational_admin_read",
            **body.model_dump(mode="json")}, project)

    @app.post(PREFIX + "/execution/actions/preview", response_model=actions.Preview | actions.Receipt)
    def execution_preview(body: actions.PreviewRequest, request: Request):
        return action_call(request, lambda session: {"action":"operational_admin_preview",
            "request_id":str(body.request_id),"change":body.change.owner_change().model_dump(mode="json")},
            lambda raw,session: actions.preview_projection(raw,body,instance_id,binding_key,session.nonce))

    def action_payload(session,body,action):
        expected=actions.action_binding(binding_key,session.nonce,body.request_id,body.change,body.approval_sha256)
        if not hmac.compare_digest(expected,body.preview_binding):
            raise HTTPException(403,"PREVIEW_REQUIRED")
        payload={"action":action,"request_id":str(body.request_id)}
        if action=="operational_admin_approve":
            if not body.confirmed:
                raise HTTPException(403,"CONFIRMATION_REQUIRED")
            payload["approval_sha256"]=body.approval_sha256
        return payload

    @app.post(PREFIX + "/execution/actions/approve", response_model=actions.Receipt)
    def execution_approve(body: actions.ApproveRequest, request: Request):
        def project(raw,session):
            value=actions.receipt_projection(raw,body)
            if not isinstance(value,actions.Receipt):
                raise ValueError("approval did not return a receipt")
            return value
        return action_call(request,lambda session: action_payload(session,body,"operational_admin_approve"),project)

    @app.post(PREFIX + "/execution/actions/receipt", response_model=actions.Receipt | actions.Pending)
    def execution_receipt(body: actions.ReceiptRequest, request: Request):
        return action_call(request,lambda session: action_payload(session,body,"operational_admin_receipt"),
            lambda raw,session: actions.receipt_projection(raw,body))

    @app.post(PREFIX + "/rename/preview", response_model=PreviewView | ReceiptView)
    def preview(body: RenamePreview, request: Request):
        session = session_for(request, "application")
        if body.change.target_id != instance_id:
            raise HTTPException(403, "NOT_AUTHORIZED")
        result = send(session, {"action": "operational_admin_preview",
                                **body.model_dump(mode="json")})
        if result.get("type") == "operational_admin_receipt":
            value = receipt(result, body.request_id)
            if not isinstance(value, ReceiptView):
                raise HTTPException(503, "INVALID_OWNER_RESPONSE")
            return value
        value = PreviewView.model_validate({
            **result, "preview_binding": binding(session, body.request_id,
                                                  result["approval_sha256"])})
        if (value.request_id != body.request_id or value.instance_id != instance_id
                or value.change != body.change or value.target.target_id != instance_id):
            raise HTTPException(503, "INVALID_OWNER_RESPONSE")
        return value

    @app.post(PREFIX + "/rename/approve", response_model=ReceiptView)
    def approve(body: ApproveRequest, request: Request):
        session = session_for(request, "application")
        if not body.confirmed:
            raise HTTPException(403, "CONFIRMATION_REQUIRED")
        require_binding(session, body)
        value = receipt(send(session, {"action": "operational_admin_approve",
                        "request_id": str(body.request_id),
                        "approval_sha256": body.approval_sha256}), body.request_id)
        if not isinstance(value, ReceiptView):
            raise HTTPException(503, "INVALID_OWNER_RESPONSE")
        return value

    @app.post(PREFIX + "/rename/receipt", response_model=ReceiptView | PendingReceipt)
    def read_receipt(body: ReceiptRequest, request: Request):
        session = session_for(request, "application")
        require_binding(session, body)
        return receipt(send(session, {"action": "operational_admin_receipt",
                                      "request_id": str(body.request_id)}), body.request_id)

    # ADM-1B serves only a trusted, locally built dashboard directory.
    # No SPA catch-all or client-selected filesystem paths.
    if dashboard_dir is not None:
        root = Path(dashboard_dir).resolve(strict=True)
        index = root / "index.html"
        if not index.is_file() or not (root / "assets").is_dir():
            raise ValueError("dashboard build unavailable")
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="dashboard-assets")

        @app.get("/", include_in_schema=False)
        def dashboard():
            return FileResponse(index, media_type="text/html")
    else:
        @app.get("/", include_in_schema=False)
        def dashboard_unavailable():
            return error(503, "DASHBOARD_NOT_BUILT")

    # Separate application lifecycle ingress. Do not use the foreground-only
    # rename precheck: the lifecycle owner permits an authenticated RETURN.
    from .admin_lifecycle_http import (
        LifecycleList, ListRequest, PreviewRequest, LifecyclePreview,
        LifecycleReceipt, ApproveRequest as LifecycleApprove,
        ReceiptRequest as LifecycleReceiptRequest, LifecycleApproval, Successor,
    )

    def lifecycle_receipt(raw, session, rid):
        if "successor_credential" in raw:
            raise HTTPException(503, "INVALID_OWNER_RESPONSE")
        value = LifecycleReceipt.model_validate(raw)
        if value.request_id != rid or value.source_instance_id != session.instance_id:
            raise HTTPException(503, "INVALID_OWNER_RESPONSE")
        return value

    @app.post(PREFIX + "/lifecycle/list", response_model=LifecycleList)
    def list_lifecycle(body: ListRequest, request: Request):
        session = session_for(request, "lifecycle")
        return lifecycle_list(session.credential, session.instance_id, body.after_instance)

    @app.post(PREFIX + "/lifecycle/preview", response_model=LifecyclePreview | LifecycleReceipt)
    def lifecycle_preview(body: PreviewRequest, request: Request):
        session = session_for(request, "lifecycle")
        if unified_issuer is not None and body.change.action=="SWITCH":
            raise HTTPException(409,"FIXED_LOCAL_SCOPE")
        raw = owner_request(session.credential, {"action": "lifecycle_preview",
                                                **body.model_dump(mode="json")})
        if raw.get("type") == "lifecycle_receipt":
            return lifecycle_receipt(raw, session, body.request_id)
        value = LifecyclePreview.model_validate({
            **raw, "preview_binding": binding(session, body.request_id, raw["approval_sha256"])})
        if (value.request_id != body.request_id or value.instance_id != session.instance_id
                or value.change != body.change or value.generation != body.change.expected_generation):
            raise HTTPException(503, "INVALID_OWNER_RESPONSE")
        return value

    @app.post(PREFIX + "/lifecycle/approve", response_model=LifecycleApproval)
    def lifecycle_approve(body: LifecycleApprove, request: Request):
        session = session_for(request, "lifecycle")
        if not body.confirmed:
            raise HTTPException(403, "CONFIRMATION_REQUIRED")
        require_binding(session, body)
        raw = dict(owner_request(session.credential, {"action": "lifecycle_approve",
            "request_id": str(body.request_id), "approval_sha256": body.approval_sha256}))
        secret = raw.pop("successor_credential", None)
        value = lifecycle_receipt(raw, session, body.request_id)
        change = value.change
        if (value.status != "COMMITTED" or value.event_id is None or value.approved_at is None
                or value.instance_id != change.target_instance_id
                or value.source_generation != change.expected_generation
                or value.generation != change.expected_generation + (change.action == "SWITCH")
                or value.presence_revision != change.expected_presence_revision + 1
                or value.mode != ("BACKGROUND" if change.action == "DEPART" else "FOREGROUND")
                or value.reconnect_required != (change.action == "SWITCH")):
            raise HTTPException(503, "INVALID_OWNER_RESPONSE")
        adopted = False
        if secret is not None:
            successor = Successor.model_validate(secret)
            if (change.action != "SWITCH" or value.replayed or successor.session_id != value.successor_session_id
                    or successor.conversation_id != value.successor_conversation_id
                    or successor.expires_at != value.successor_expires_at):
                raise HTTPException(503, "INVALID_OWNER_RESPONSE")
            # The owner issued this exact successor in the committed transaction.
            # The next owner call reauthenticates it. Avoid losing the one-time
            # bearer to an extra transport failure before adopting it.
            adopted = sessions.adopt_successor(request.cookies.get(COOKIE), session,
                                               successor.token.get_secret_value(), value.instance_id)
        elif change.action == "SWITCH" and not value.replayed:
            raise HTTPException(503, "INVALID_OWNER_RESPONSE")
        return LifecycleApproval(receipt=value, successor_adopted=adopted,
            session_instance_id=value.instance_id if adopted else session.instance_id)

    @app.post(PREFIX + "/lifecycle/receipt", response_model=LifecycleReceipt)
    def read_lifecycle_receipt(body: LifecycleReceiptRequest, request: Request):
        session = session_for(request, "lifecycle")
        require_binding(session, body)
        return lifecycle_receipt(owner_request(session.credential, {
            "action": "lifecycle_receipt", "request_id": str(body.request_id)}), session, body.request_id)

    if runtime_controller is not None:
        from .admin_runtime import ActionRequest, ActionView, HealthView, RuntimeView, WorkerActionView
        from .worker_control_contracts import WorkerActionRequest

        from .diagnostic_level_control import LevelSnapshot, LevelRequest, LevelResult

        @app.get(PREFIX + "/runtime/diagnostics", response_model=LevelSnapshot | None)
        def diagnostic_status(request: Request):
            session = session_for(request, "operator")
            value = runtime_controller.diagnostic_status()
            if sessions.get(request.cookies.get(COOKIE),session.kind) is not session:
                raise HTTPException(401, "SESSION_REQUIRED")
            return value

        @app.post(PREFIX + "/runtime/diagnostics/action", response_model=LevelResult)
        def diagnostic_level(body: LevelRequest, request: Request):
            session = session_for(request, "operator")
            if body.confirmed is not True:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            value = runtime_controller.change_diagnostic_level(body.change())
            if sessions.get(request.cookies.get(COOKIE),session.kind) is not session:
                raise HTTPException(401, "SESSION_REQUIRED")
            return value

        @app.get(PREFIX + "/runtime/status", response_model=RuntimeView)
        def runtime_status(request: Request):
            session_for(request, "operator")
            return runtime_controller.status()

        @app.get(PREFIX + "/runtime/health", response_model=HealthView)
        def runtime_health(request: Request):
            session_for(request, "operator")
            return runtime_controller.health()

        @app.post(PREFIX + "/runtime/action", response_model=ActionView)
        def runtime_action(body: ActionRequest, request: Request):
            session_for(request, "operator")
            if body.confirmed is not True:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            return runtime_controller.execute(body.action)

        @app.post(PREFIX + "/runtime/workers/action", response_model=WorkerActionView)
        def runtime_worker_action(body: WorkerActionRequest, request: Request):
            session_for(request, "operator")
            if body.confirmed is not True:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            return runtime_controller.execute_worker(body.change())

    if runtime_controller is not None:
        from .admin_evaluation import CancelRequest, EvaluationRequest, EvaluationView

        @app.get(PREFIX + "/evaluation/status", response_model=EvaluationView)
        def evaluation_status(request: Request):
            session_for(request, "operator")
            return (evaluation_controller.status() if evaluation_controller is not None
                    else EvaluationView(enabled=False))

        @app.post(PREFIX + "/evaluation/start", response_model=EvaluationView)
        def evaluation_start(body: EvaluationRequest, request: Request):
            session_for(request, "operator")
            if not body.confirmed:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            if evaluation_controller is None:
                raise HTTPException(409, "EVALUATION_DISABLED")
            try:
                return evaluation_controller.start(body)
            except (BlockingIOError, FileExistsError, ValueError):
                raise HTTPException(409, "EVALUATION_BUSY_OR_CONFLICT") from None

        @app.post(PREFIX + "/evaluation/cancel", response_model=EvaluationView)
        def evaluation_cancel(body: CancelRequest, request: Request):
            session_for(request, "operator")
            if not body.confirmed:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            if evaluation_controller is None:
                raise HTTPException(409, "EVALUATION_DISABLED")
            try:
                return evaluation_controller.cancel(body)
            except ValueError:
                raise HTTPException(409, "EVALUATION_RUN_CONFLICT") from None

    if credential_admin is not None:
        from .admin_credentials import (
            CredentialInventory, CredentialTarget, CredentialCheck, PreviewRequest as CredentialPreviewRequest,
            Preview as CredentialPreview, ApplyRequest as CredentialApplyRequest,
            ApplyResult as CredentialApplyResult, CleanupRequest, CleanupResult,
        )
        from .admin_configuration import ConfigurationReceipt
        from .runtime import VersionConflict, IdempotencyConflict

        def credential_call(callback, *args):
            try:
                return callback(*args)
            except PermissionDenied:
                raise HTTPException(403, "NOT_AUTHORIZED") from None
            except (VersionConflict, IdempotencyConflict):
                raise HTTPException(409, "CONFLICT") from None
            except (ValueError, TypeError):
                raise HTTPException(422, "INVALID_REQUEST") from None

        def plan_binding(session, plan):
            # Bind every nonsecret plan field, not just the owner digest.
            digest = hashlib.sha256(plan.model_dump_json().encode("ascii")).hexdigest()
            return binding(session, plan.request_id, digest)

        def credential_preview_session(request, body):
            session = session_for(request, "configuration")
            if not hmac.compare_digest(plan_binding(session, body.plan), body.preview_binding):
                raise HTTPException(403, "PREVIEW_REQUIRED")
            return session

        @app.get(PREFIX + "/credentials", response_model=CredentialInventory)
        def credential_inventory(request: Request):
            session_for(request, "configuration")
            return credential_call(credential_admin.inventory)

        @app.post(PREFIX + "/credentials/check", response_model=CredentialCheck)
        def credential_check(body: CredentialTarget, request: Request):
            session_for(request, "configuration")
            return credential_call(credential_admin.check, body)

        @app.post(PREFIX + "/credentials/preview", response_model=CredentialPreview)
        def credential_preview(body: CredentialPreviewRequest, request: Request):
            session = session_for(request, "configuration")
            plan = credential_call(credential_admin.prepare, body)
            return CredentialPreview(plan=plan, preview_binding=plan_binding(session, plan))

        @app.post(PREFIX + "/credentials/apply", response_model=CredentialApplyResult)
        def credential_apply(body: CredentialApplyRequest, request: Request):
            credential_preview_session(request, body)
            if body.confirmed is not True:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            return credential_call(credential_admin.apply, body)

        @app.post(PREFIX + "/credentials/receipt", response_model=ConfigurationReceipt)
        def credential_receipt(body: CredentialPreview, request: Request):
            credential_preview_session(request, body)
            return credential_call(credential_admin.receipt, body.plan)

        @app.post(PREFIX + "/credentials/cleanup", response_model=CleanupResult)
        def credential_cleanup(body: CleanupRequest, request: Request):
            session_for(request, "configuration")
            return credential_call(credential_admin.cleanup, body)

        from .admin_model_contracts import (
            Inventory as ModelInventory, Scopes as ModelScopes, EditRequest, EditPreview,
            EditApproval, RouteInput, ProbeInput, ProbePreview, ProbeApproval,
        )
        from .model_registry_contracts import RoutePlan
        from .model_probe import ProbeResult
        registry_admin = credential_admin.registry_admin()
        if deployment is not None:
            from .admin_deployment import RoutingEdit, RoutingView
            @app.get(PREFIX + "/models/deployment",response_model=RoutingView)
            def deployment_view(request: Request):
                session_for(request,"configuration")
                return credential_call(deployment.view)
            @app.post(PREFIX + "/models/deployment",response_model=RoutingView)
            def deployment_save(body: RoutingEdit,request: Request):
                session_for(request,"configuration")
                if not body.confirmed:
                    raise HTTPException(403,"CONFIRMATION_REQUIRED")
                return credential_call(deployment.save,body)

        from .model_discovery import InstalledModels, InstalledModelsRequest, discover_installed_models
        from .model_runtime_settings import RuntimeModelReport

        @app.post(PREFIX + "/models/installed", response_model=InstalledModels)
        def model_installed(body: InstalledModelsRequest, request: Request):
            session_for(request, "configuration")
            # Match the existing JSON-only browser boundary. No query
            # parameters, arbitrary URLs or external provider calls.
            credential_call(registry_admin.inventory)
            return discover_installed_models(body.endpoint)

        @app.get(PREFIX + "/models/runtime", response_model=RuntimeModelReport)
        def model_runtime(request: Request):
            session_for(request, "configuration")
            credential_call(registry_admin.inventory)
            if runtime_controller is None:
                return RuntimeModelReport(state="UNAVAILABLE")
            from .local_transport import control
            try:
                return RuntimeModelReport.model_validate(
                    control(runtime_controller.directory,"model-settings",timeout=1))
            except (OSError,ValueError,LocalUnavailable):
                return RuntimeModelReport(state="UNAVAILABLE")

        @app.get(PREFIX + "/models", response_model=ModelInventory)
        def model_inventory(request: Request):
            session_for(request, "configuration")
            return credential_call(registry_admin.inventory)

        @app.get(PREFIX + "/models/scopes", response_model=ModelScopes)
        def model_scopes(request: Request):
            session_for(request, "configuration")
            return credential_call(registry_admin.scopes)

        @app.post(PREFIX + "/models/preview", response_model=EditPreview)
        def model_preview(body: EditRequest, request: Request):
            session = session_for(request, "configuration")
            plan = credential_call(registry_admin.prepare, body)
            return EditPreview(plan=plan, preview_binding=plan_binding(session, plan))

        @app.post(PREFIX + "/models/apply", response_model=ConfigurationReceipt)
        def model_apply(body: EditApproval, request: Request):
            credential_preview_session(request, body)
            if body.confirmed is not True:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            return credential_call(registry_admin.apply, body)

        @app.post(PREFIX + "/models/receipt", response_model=ConfigurationReceipt)
        def model_receipt(body: EditPreview, request: Request):
            credential_preview_session(request, body)
            return credential_call(registry_admin.receipt, body.plan)

        @app.post(PREFIX + "/models/route", response_model=RoutePlan)
        def model_route(body: RouteInput, request: Request):
            session_for(request, "configuration")
            return credential_call(registry_admin.route, body)

        @app.post(PREFIX + "/models/probes/preview", response_model=ProbePreview)
        def model_probe_preview(body: ProbeInput, request: Request):
            session = session_for(request, "configuration")
            plan = credential_call(registry_admin.prepare_probe, body)
            return ProbePreview(plan=plan, preview_binding=plan_binding(session, plan))

        @app.post(PREFIX + "/models/probes/run", response_model=ProbeResult)
        def model_probe_run(body: ProbeApproval, request: Request):
            session = credential_preview_session(request, body)
            if body.confirmed is not True:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            sessions.consume_probe(request.cookies.get(COOKIE), session, body.plan.request_id)
            return credential_call(registry_admin.run_probe, body)

        from .admin_budget_contracts import (
            Inventory as BudgetInventory, EditRequest as BudgetEditRequest,
            EditPreview as BudgetEditPreview, EditApproval as BudgetEditApproval,
            WindowsRequest, Windows, Usage,
        )
        budget_admin = credential_admin.budget_admin()

        @app.get(PREFIX + "/budgets", response_model=BudgetInventory)
        def budget_inventory(request: Request):
            session_for(request, "configuration")
            return credential_call(budget_admin.inventory)

        @app.post(PREFIX + "/budgets/preview", response_model=BudgetEditPreview)
        def budget_preview(body: BudgetEditRequest, request: Request):
            session = session_for(request, "configuration")
            plan = credential_call(budget_admin.prepare, body)
            return BudgetEditPreview(plan=plan, preview_binding=plan_binding(session, plan))

        @app.post(PREFIX + "/budgets/apply", response_model=ConfigurationReceipt)
        def budget_apply(body: BudgetEditApproval, request: Request):
            credential_preview_session(request, body)
            if body.confirmed is not True:
                raise HTTPException(403, "CONFIRMATION_REQUIRED")
            return credential_call(budget_admin.apply, body)

        @app.post(PREFIX + "/budgets/receipt", response_model=ConfigurationReceipt)
        def budget_receipt(body: BudgetEditPreview, request: Request):
            credential_preview_session(request, body)
            return credential_call(budget_admin.receipt, body.plan)

        @app.post(PREFIX + "/budgets/windows", response_model=Windows)
        def budget_windows(body: WindowsRequest, request: Request):
            session_for(request, "configuration")
            return credential_call(budget_admin.windows, body)

        @app.get(PREFIX + "/budgets/usage", response_model=Usage)
        def budget_usage(request: Request):
            session_for(request, "configuration")
            return credential_call(budget_admin.usage)

    from .admin_stream import install_diagnostic_stream
    if instance_id is not None and dsn:
        install_diagnostic_stream(app, prefix=PREFIX, host=host, origin=origin,
                                  cookie=COOKIE, sessions=sessions,
                                  authenticate=authenticate, dsn=dsn, instance_id=instance_id)
    return app
