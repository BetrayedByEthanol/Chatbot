"""P3.5-F1 local inspection authority; deliberately not an execution actor.

Only trusted server/operator provisioning may issue a scoped bearer. Each read
rechecks that bearer in its own short transaction and holds the session lock
through the query and access audit. Never convert an inspection identity into
TrustedActor, grant tool use, activate a persona, or accept a client callback.
There is no remote listener or general command dispatcher. Private views
use this guard with their fixed, owner-validated content class.
"""
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import hashlib
import re
import secrets
from uuid import UUID, uuid4

from psycopg.rows import dict_row

from .application_contracts import InspectionContent
from .diagnostics import DiagnosticBuffer, Severity
from .inspection_consent import lock_live_consent
from .lifecycle import TrustedPlatformActor
from .operation_contracts import require_idle
from .runtime import PermissionDenied


class InspectionRole(StrEnum):
    USER = "USER"
    OBSERVER = "OBSERVER"
    ADMINISTRATOR = "ADMINISTRATOR"
    DEVELOPER = "DEVELOPER"


class InspectionAction(StrEnum):
    READ_METADATA = "READ_METADATA"
    READ_PRIVATE = "READ_PRIVATE"
    EXPORT_PRIVATE = "EXPORT_PRIVATE"
    CAPTURE_PRIVATE = "CAPTURE_PRIVATE"
    ADMIN_MUTATION = "ADMIN_MUTATION"


@dataclass(frozen=True, slots=True)
class InspectionCredential:
    session_id: UUID
    token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class InspectionIdentity:
    """Informational snapshot only; never sufficient to authorize another read."""
    session_id: UUID
    principal_id: UUID
    user_id: UUID
    instance_id: UUID
    role: InspectionRole


@dataclass(frozen=True, slots=True)
class InstanceMetadata:
    instance_id: UUID
    user_id: UUID
    persona_id: UUID
    version: int
    mode: str
    generation: int | None
    background_epoch: int | None
    presence_revision: int | None


@dataclass(frozen=True, slots=True)
class EventMetadata:
    event_id: UUID
    event_type: str
    stream_id: UUID
    stream_sequence: int
    correlation_id: UUID | None
    causation_id: UUID | None
    recorded_at: datetime
    outbox_id: UUID | None
    dispatched_at: datetime | None


@dataclass(frozen=True, slots=True)
class EventPage:
    records: tuple[EventMetadata,...]
    truncated: bool


_TOKEN=re.compile(r"ins_[A-Za-z0-9_-]{43}")


def _digest(token):
    if type(token) is not str or len(token)!=47 or not _TOKEN.fullmatch(token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _issuer(actor):
    if type(actor) is not TrustedPlatformActor:
        raise PermissionDenied("inspection provisioning requires trusted operator")
    # Existing trusted source identifier can be free text. Do not copy it
    # to this credential/audit store; retain a stable fingerprint instead.
    return hashlib.sha256(actor.source_id.encode("utf-8")).hexdigest()


def _audit(cur,session_id,action,outcome,reason,content_scope=None):
    cur.execute(
        """INSERT INTO inspection_audit(session_id,action,outcome,reason,content_scope)
           VALUES (%s,%s,%s,%s,%s)""",(session_id,action,outcome,reason,
           content_scope.value if type(content_scope) is InspectionContent else None))


def _unknown_denial(cur):
    cur.execute(
        """INSERT INTO inspection_unknown_denials(singleton,attempts,last_seen_at)
           VALUES (true,1,clock_timestamp())
           ON CONFLICT(singleton) DO UPDATE SET
             attempts=CASE WHEN inspection_unknown_denials.attempts<9223372036854775807
                 THEN inspection_unknown_denials.attempts+1
                 ELSE inspection_unknown_denials.attempts END,
             last_seen_at=clock_timestamp()""")


def issue_inspection_session(connection,actor,instance_id,*,principal_id,role,
                             ttl_seconds=3600,private_read=False,
                             private_export=False,sensitive_grant_ref=None,private_capture=False,content_scope=None):
    """Server-only provisioning; bearer is returned once and never logged.

    Role is attribution, not an implicit private grant. Sensitive access
    requires matching, current authenticated user consent and expires no
    later than that consent. A private action decision is not authorization
    to bypass the relevant content owner's source/currentness policy.
    """
    require_idle(connection)
    issuer=_issuer(actor)
    if (type(instance_id) is not UUID or type(principal_id) is not UUID
        or type(role) is not InspectionRole or type(ttl_seconds) is not int
        or not 1<=ttl_seconds<=86400 or type(private_read) is not bool
        or type(private_export) is not bool or type(private_capture) is not bool
        or ((private_export or private_capture) and not private_read)
        or (private_read and (type(sensitive_grant_ref) is not UUID or ttl_seconds>900
                              or type(content_scope) is not InspectionContent))
        or (private_capture and content_scope is not InspectionContent.MODEL_IO)
        or (not private_read and (sensitive_grant_ref is not None or content_scope is not None))):
        raise ValueError("invalid inspection grant")
    session_id=uuid4()
    token="ins_"+secrets.token_urlsafe(32)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
                        (actor.user_id,instance_id))
            if cur.fetchone() is None:
                raise PermissionDenied("inspection scope unavailable")
            consent_expiry=None
            if private_read:
                consent_expiry=lock_live_consent(cur,sensitive_grant_ref,actor.user_id,
                    instance_id,principal_id,role.value,content_scope=content_scope,private_export=private_export,
                    private_capture=private_capture)
                if consent_expiry is None:
                    raise PermissionDenied("inspection consent unavailable")
            cur.execute(
                """WITH issued AS (SELECT clock_timestamp() AS ts)
                   INSERT INTO inspection_sessions(
                       session_id,principal_id,user_id,instance_id,role,token_sha256,
                       private_read,private_export,sensitive_grant_ref,issued_by_sha256,
                       private_capture,issued_at,expires_at)
                   SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ts,
                          least(ts+make_interval(secs=>%s),%s::timestamptz) FROM issued
                   WHERE %s::timestamptz IS NULL OR %s::timestamptz>ts
                   RETURNING expires_at""",
                (session_id,principal_id,actor.user_id,instance_id,role.value,_digest(token),
                 private_read,private_export,sensitive_grant_ref,issuer,private_capture,
                 ttl_seconds,consent_expiry,consent_expiry,consent_expiry))
            issued=cur.fetchone()
            if issued is None:
                raise PermissionDenied("inspection consent unavailable")
            expires_at=issued["expires_at"]
            _audit(cur,session_id,"ISSUE","ALLOWED","ISSUED",content_scope)
    return InspectionCredential(session_id,token,expires_at)


def revoke_inspection_session(connection,actor,session_id):
    """Trusted owner-scope revocation; idempotent and fenced against reads."""
    require_idle(connection)
    issuer=_issuer(actor)
    if type(session_id) is not UUID:
        raise ValueError("invalid inspection session")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT revoked_at FROM inspection_sessions
                   WHERE session_id=%s AND user_id=%s FOR UPDATE""",
                (session_id,actor.user_id))
            row=cur.fetchone()
            if row is None:
                raise PermissionDenied("inspection session unavailable")
            if row["revoked_at"] is not None:
                return False
            cur.execute(
                """UPDATE inspection_sessions SET revoked_at=clock_timestamp(),
                   revoked_by_sha256=%s WHERE session_id=%s AND user_id=%s""",
                (issuer,session_id,actor.user_id))
            _audit(cur,session_id,"REVOKE","ALLOWED","REVOKED")
            return True


def _bound_consent_expiry(cur,row):
    """For an ongoing metadata stream, a consent-bound bearer also needs
    its original grant to remain live. Resolve the content class server-side;
    this check does not authorize or read any private content.
    """
    cur.execute("""SELECT content_scope FROM inspection_consents
                   WHERE grant_id=%s AND user_id=%s AND instance_id=%s""",
                (row["sensitive_grant_ref"],row["user_id"],row["instance_id"]))
    grant=cur.fetchone()
    if grant is None:
        return None
    return lock_live_consent(cur,row["sensitive_grant_ref"],row["user_id"],
        row["instance_id"],row["principal_id"],row["role"],
        content_scope=InspectionContent(grant["content_scope"]),
        not_after=row["expires_at"])


def _authorized_read(connection,token,instance_id,action,query,*,content_scope=None,
                     live_bound_consent=False):
    """Internal fixed query dispatch, not a client callback interface.

    Access audit and the read commit together. Denials commit before raising,
    so a refused read is not lost on rollback. No data is returned if audit
    storage fails. Session lock serializes revocation, not persona execution.
    """
    require_idle(connection)
    if type(instance_id) is not UUID or type(action) is not InspectionAction:
        raise ValueError("invalid inspection request")
    digest=_digest(token)
    allowed=False
    result=None
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            row=None
            sensitive_until=None
            if digest is not None:
                cur.execute(
                    """SELECT session_id,principal_id,user_id,instance_id,role,
                              private_read,private_export,private_capture,sensitive_grant_ref,expires_at,revoked_at
                       FROM inspection_sessions WHERE token_sha256=%s FOR SHARE""",
                    (digest,))
                row=cur.fetchone()
            if row is None:
                _unknown_denial(cur)
            else:
                # Read time after acquiring the session lock, not the snapshot
                # time before a possible concurrent revocation wait.
                cur.execute("SELECT clock_timestamp() AS now")
                now=cur.fetchone()["now"]
                if row["revoked_at"] is not None:
                    reason="SESSION_REVOKED"
                elif row["expires_at"]<=now:
                    reason="EXPIRED"
                elif row["instance_id"]!=instance_id:
                    reason="SCOPE_MISMATCH"
                elif (action is InspectionAction.ADMIN_MUTATION
                      or (action is InspectionAction.READ_PRIVATE and not row["private_read"])
                      or (action is InspectionAction.EXPORT_PRIVATE and not row["private_export"])
                      or (action is InspectionAction.CAPTURE_PRIVATE and not row["private_capture"])):
                    reason="PERMISSION_REQUIRED"
                elif action in (InspectionAction.READ_PRIVATE,InspectionAction.EXPORT_PRIVATE,
                                InspectionAction.CAPTURE_PRIVATE) and (sensitive_until:=lock_live_consent(
                        cur,row["sensitive_grant_ref"],row["user_id"],row["instance_id"],
                        row["principal_id"],row["role"],content_scope=content_scope,
                        private_export=action is InspectionAction.EXPORT_PRIVATE,
                        private_capture=action is InspectionAction.CAPTURE_PRIVATE,
                        not_after=row["expires_at"])) is None:
                    reason="PERMISSION_REQUIRED"
                elif (live_bound_consent and action is InspectionAction.READ_METADATA
                      and row["sensitive_grant_ref"] is not None
                      and (sensitive_until:=_bound_consent_expiry(cur,row)) is None):
                    reason="PERMISSION_REQUIRED"
                else:
                    identity=InspectionIdentity(row["session_id"],row["principal_id"],
                        row["user_id"],row["instance_id"],InspectionRole(row["role"]))
                    try:
                        result=query(cur,identity)
                    except PermissionDenied:
                        reason="TARGET_UNAVAILABLE"
                    else:
                        # Consent/source/session locks prevent withdrawal during
                        # the query, but time can pass without a database write.
                        # Check expiration again before any private result escapes.
                        if sensitive_until is not None or live_bound_consent:
                            cur.execute("SELECT clock_timestamp() AS now")
                            if cur.fetchone()["now"]>=min(sensitive_until or row["expires_at"],row["expires_at"]):
                                result=None
                                reason="EXPIRED"
                            else:
                                allowed=True
                                reason="GRANTED"
                        else:
                            allowed=True
                            reason="GRANTED"
                _audit(cur,row["session_id"],action.value,
                       "ALLOWED" if allowed else "DENIED",reason,
                       content_scope if action in (InspectionAction.READ_PRIVATE,
                           InspectionAction.EXPORT_PRIVATE,InspectionAction.CAPTURE_PRIVATE) else None)
    if not allowed:
        raise PermissionDenied("inspection not authorized")
    return result


def check_inspection_access(connection,token,instance_id,action,*,content_scope=None):
    """Audit an access decision, not a delivery or command receipt.

    Do not cache this snapshot as a grant. Real owner queries must call the
    guarded read path again with the exact content class and enforce source
    eligibility. All admin mutation requests are denied in F1.
    """
    return _authorized_read(connection,token,instance_id,action,lambda cur,identity:identity,
                            content_scope=content_scope)


def inspect_instance(connection,token,instance_id):
    """Metadata for a selected or inactive instance; no presence side effect."""
    def query(cur,identity):
        cur.execute(
            """SELECT i.id AS instance_id,i.user_id,i.persona_id,i.version,
                      coalesce(s.mode,'INACTIVE') AS mode,s.generation,
                      s.background_epoch,s.presence_revision
               FROM persona_instances i LEFT JOIN persona_selection s
                 ON s.user_id=i.user_id AND s.instance_id=i.id
               WHERE i.user_id=%s AND i.id=%s""",
            (identity.user_id,identity.instance_id))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("inspection target unavailable")
        return InstanceMetadata(**row)
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def inspect_events(connection,token,instance_id,*,limit=100,correlation_id=None):
    """Recent authoritative event/outbox metadata; never select payload/source."""
    if (type(limit) is not int or not 1<=limit<=200
        or (correlation_id is not None and type(correlation_id) is not UUID)):
        raise ValueError("invalid event filter")
    def query(cur,identity):
        cur.execute(
            """SELECT e.event_id,e.event_type,e.stream_id,e.stream_sequence,
                      e.correlation_id,e.causation_id,e.recorded_at,
                      o.outbox_id,o.dispatched_at
               FROM events e LEFT JOIN outbox o ON o.event_id=e.event_id
               WHERE e.user_id=%s AND e.instance_id=%s
                 AND (%s::uuid IS NULL OR e.correlation_id=%s)
               ORDER BY e.recorded_at DESC,e.event_id DESC LIMIT %s""",
            (identity.user_id,identity.instance_id,correlation_id,correlation_id,limit+1))
        rows=cur.fetchall()
        return EventPage(tuple(EventMetadata(**row) for row in rows[:limit]),len(rows)>limit)
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def inspect_diagnostics(connection,token,instance_id,buffer,*,limit=100,
                        minimum_level=Severity.TRACE,domain=None,trace_id=None):
    """Shared bounded diagnostic projection; no global stats or raw payload."""
    if type(buffer) is not DiagnosticBuffer:
        raise ValueError("invalid diagnostic buffer")
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,
        lambda cur,identity:buffer.read(identity.user_id,identity.instance_id,
            limit=limit,minimum_level=minimum_level,domain=domain,trace_id=trace_id))


def prune_inspection_audit(connection,actor,*,limit=1000):
    """Explicit trusted local maintenance, at most 1000 rows older than 7 days.

    Do not schedule persona work to prune. Deployment policy must invoke this
    regularly; no automatic deletion of credentials or domain evidence here.
    """
    require_idle(connection)
    _issuer(actor)
    if type(limit) is not int or not 1<=limit<=1000:
        raise ValueError("invalid audit prune limit")
    with connection.transaction():
        result=connection.execute(
            """WITH expired AS (
                   SELECT a.audit_id FROM inspection_audit a
                   JOIN inspection_sessions s ON s.session_id=a.session_id
                   WHERE s.user_id=%s AND a.recorded_at<clock_timestamp()-interval '7 days'
                   ORDER BY a.recorded_at,a.audit_id LIMIT %s FOR UPDATE OF a SKIP LOCKED
               ) DELETE FROM inspection_audit a USING expired e
                 WHERE a.audit_id=e.audit_id""",(actor.user_id,limit))
        return result.rowcount


@dataclass(frozen=True,slots=True)
class InspectionMaintenance:
    audit_rows: int
    sessions: int
    consents: int


def prune_inspection_state(connection,actor,*,limit=1000):
    """Bounded local maintenance; preserve recent audit, no domain deletion.

    A row becomes removable seven days after expiration or revocation,
    and only after its dependent access audit has expired. Lock candidates,
    then recheck dependencies in a new statement before deletion. FK
    restrictions fail closed rather than cascade a concurrent fresh audit.
    """
    require_idle(connection)
    _issuer(actor)
    if type(limit) is not int or not 1<=limit<=1000:
        raise ValueError("invalid inspection prune limit")
    audit_rows=prune_inspection_audit(connection,actor,limit=limit)
    with connection.transaction():
        with connection.cursor() as cur:
            cur.execute(
                """SELECT s.session_id FROM inspection_sessions s
                   WHERE s.user_id=%s
                     AND least(s.expires_at,coalesce(s.revoked_at,s.expires_at))
                         <clock_timestamp()-interval '7 days'
                     AND NOT EXISTS(SELECT 1 FROM inspection_audit a WHERE a.session_id=s.session_id)
                   ORDER BY s.expires_at,s.session_id LIMIT %s FOR UPDATE OF s SKIP LOCKED""",
                (actor.user_id,limit))
            ids=[r[0] for r in cur.fetchall()]
            cur.execute(
                """DELETE FROM inspection_sessions s
                   WHERE s.user_id=%s AND s.session_id=ANY(%s::uuid[])
                     AND NOT EXISTS(SELECT 1 FROM inspection_audit a WHERE a.session_id=s.session_id)""",
                (actor.user_id,ids))
            sessions=cur.rowcount
            cur.execute(
                """SELECT g.grant_id FROM inspection_consents g
                   WHERE g.user_id=%s
                     AND least(g.expires_at,coalesce(g.revoked_at,g.expires_at))
                         <clock_timestamp()-interval '7 days'
                     AND NOT EXISTS(SELECT 1 FROM inspection_sessions s WHERE s.sensitive_grant_ref=g.grant_id)
                   ORDER BY g.expires_at,g.grant_id LIMIT %s FOR UPDATE OF g SKIP LOCKED""",
                (actor.user_id,limit))
            ids=[r[0] for r in cur.fetchall()]
            cur.execute(
                """DELETE FROM inspection_consents g
                   WHERE g.user_id=%s AND g.grant_id=ANY(%s::uuid[])
                     AND NOT EXISTS(SELECT 1 FROM inspection_sessions s WHERE s.sensitive_grant_ref=g.grant_id)""",
                (actor.user_id,ids))
            consents=cur.rowcount
    return InspectionMaintenance(audit_rows,sessions,consents)
