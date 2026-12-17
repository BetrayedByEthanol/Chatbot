"""Explicit local user consent for private inspection; not content authority.

The application bearer establishes the consenting user/instance; the request
names the intended recipient, not the caller identity. No conversation turn,
model output or platform role substitutes for user approval. Approval is
idempotent and expires no later than its source application credential.
Every sensitive use rechecks the consent and source credential. Selection is
checked only on user actions, not on subsequent inspection of an inactive
instance. Content owners must separately validate source eligibility.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
from uuid import UUID,uuid4

from psycopg.rows import dict_row

from .application_auth import _digest,authenticate_application
from .application_contracts import ApproveInspection,InspectionContent,RevokeInspection
from .conversation import _selection
from .lifecycle import TrustedPlatformActor
from .operation_contracts import require_idle
from .runtime import IdempotencyConflict,PermissionDenied


@dataclass(frozen=True,slots=True)
class InspectionConsent:
    grant_id: UUID
    expires_at: datetime
    revoked: bool
    replayed: bool


def approve_inspection_grant(connection,token,request):
    """Authenticated exact typed approval; never extend a replayed grant."""
    require_idle(connection)
    if (type(request) is not ApproveInspection
        or (request.private_capture and request.content_scope is not InspectionContent.MODEL_IO)):
        raise ValueError("invalid inspection consent request")
    identity=authenticate_application(connection,token)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _selection(cur,identity.actor,identity.instance_id,identity.generation,
                       identity.conversation_id)
            # Existing selection -> source app-session lock order. The app
            # session remains locked through this short consent commit.
            cur.execute(
                """WITH issued AS (SELECT clock_timestamp() AS ts)
                   INSERT INTO inspection_consents(
                       grant_id,request_id,application_session_id,user_id,instance_id,
                       conversation_id,selection_generation,principal_id,role,content_scope,
                       requested_ttl_seconds,private_export,private_capture,issued_at,expires_at)
                   SELECT %s,%s,a.session_id,a.user_id,a.instance_id,a.conversation_id,
                          a.selection_generation,%s,%s,%s,%s,%s,%s,i.ts,
                          least(a.expires_at,i.ts+make_interval(secs=>%s))
                   FROM application_sessions a CROSS JOIN issued i
                   WHERE a.session_id=%s AND a.revoked_at IS NULL AND a.expires_at>i.ts
                   ON CONFLICT(application_session_id,request_id) DO NOTHING
                   RETURNING grant_id,expires_at,revoked_at""",
                (uuid4(),request.request_id,request.principal_id,request.role,request.content_scope.value,
                 request.ttl_seconds,request.private_export,request.private_capture,
                 request.ttl_seconds,identity.session_id))
            row=cur.fetchone()
            if row is not None:
                return InspectionConsent(row["grant_id"],row["expires_at"],False,False)
            cur.execute(
                """SELECT grant_id,expires_at,revoked_at,principal_id,role,content_scope,
                          requested_ttl_seconds,private_export,private_capture
                   FROM inspection_consents WHERE application_session_id=%s
                     AND request_id=%s FOR SHARE""",
                (identity.session_id,request.request_id))
            row=cur.fetchone()
            if row is None:
                raise PermissionDenied("inspection consent unavailable")
            if (row["principal_id"],row["role"],row["content_scope"],row["requested_ttl_seconds"],
                row["private_export"],row["private_capture"])!=(
                request.principal_id,request.role,request.content_scope.value,request.ttl_seconds,
                request.private_export,request.private_capture):
                raise IdempotencyConflict("inspection consent request changed")
            return InspectionConsent(row["grant_id"],row["expires_at"],
                                     row["revoked_at"] is not None,True)


def _revoke(cur,user_id,grant_id,kind,instance_id=None,*,session_id=None,issuer_hash=None):
    cur.execute(
        """SELECT revoked_at FROM inspection_consents
           WHERE grant_id=%s AND user_id=%s
             AND (%s::uuid IS NULL OR instance_id=%s) FOR UPDATE""",
        (grant_id,user_id,instance_id,instance_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("inspection consent unavailable")
    if row["revoked_at"] is not None:
        return False
    cur.execute(
        """UPDATE inspection_consents SET revoked_at=clock_timestamp(),revoked_by_kind=%s,
               revoked_by_session_id=%s,revoked_by_sha256=%s
           WHERE grant_id=%s AND user_id=%s""",(kind,session_id,issuer_hash,grant_id,user_id))
    return True


def revoke_user_inspection_grant(connection,token,request):
    """Narrow withdrawal-only authentication, even when instance is inactive.

    Possession of a live application bearer only permits withdrawing consent
    for its own user/instance. This path cannot return an execution actor,
    reveal other scope data or approve a grant; it never touches selection.
    If the bearer is revoked/expired its own grants are already ineligible.
    """
    require_idle(connection)
    if type(request) is not RevokeInspection:
        raise ValueError("invalid inspection revocation request")
    digest=_digest(token)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT session_id,user_id,instance_id,expires_at,revoked_at
                   FROM application_sessions WHERE token_sha256=%s AND NOT lifecycle_only FOR SHARE""",(digest,))
            identity=cur.fetchone()
            cur.execute("SELECT clock_timestamp() AS now")
            now=cur.fetchone()["now"]
            if (identity is None or identity["revoked_at"] is not None
                or identity["expires_at"]<=now):
                raise PermissionDenied("inspection consent unavailable")
            return _revoke(cur,identity["user_id"],request.grant_id,"USER",identity["instance_id"],
                           session_id=identity["session_id"])


def revoke_inspection_consent(connection,actor,grant_id):
    """Scoped trusted operator withdrawal, including inactive instances."""
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor:
        raise PermissionDenied("inspection consent revocation requires trusted operator")
    if type(grant_id) is not UUID:
        raise ValueError("invalid inspection consent")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            return _revoke(cur,actor.user_id,grant_id,"OPERATOR",
                           issuer_hash=hashlib.sha256(actor.source_id.encode("utf-8")).hexdigest())


def lock_live_consent(cur,grant_id,user_id,instance_id,principal_id,role,*,
                      content_scope,private_export=False,private_capture=False,not_after=None):
    """Internal guard, called in the same transaction as sensitive use.

    Order: source app-session then grant. The preliminary grant lookup only
    discovers an immutable FK; every scope and permission is checked again
    after locks. No selection lock or persona work for inspection. Revocation
    of either the source bearer or consent serializes against this guard.
    """
    if type(content_scope) is not InspectionContent:
        return None
    scope=(grant_id,user_id,instance_id,principal_id,role)
    cur.execute(
        """SELECT application_session_id FROM inspection_consents
           WHERE grant_id=%s AND user_id=%s AND instance_id=%s
             AND principal_id=%s AND role=%s""",scope)
    link=cur.fetchone()
    if link is None:
        return None
    cur.execute(
        """SELECT expires_at,revoked_at FROM application_sessions
           WHERE session_id=%s AND user_id=%s AND instance_id=%s FOR SHARE""",
        (link["application_session_id"],user_id,instance_id))
    source=cur.fetchone()
    cur.execute(
        """SELECT application_session_id,expires_at,revoked_at,content_scope,private_export,private_capture
           FROM inspection_consents WHERE grant_id=%s AND user_id=%s AND instance_id=%s
             AND principal_id=%s AND role=%s FOR SHARE""",scope)
    grant=cur.fetchone()
    cur.execute("SELECT clock_timestamp() AS now")
    now=cur.fetchone()["now"]
    if (source is None or grant is None
        or grant["application_session_id"]!=link["application_session_id"]
        or source["revoked_at"] is not None or grant["revoked_at"] is not None
        or grant["content_scope"]!=content_scope.value
        or min(source["expires_at"],grant["expires_at"])<=now
        or (not_after is not None and not_after<=now)
        or (private_export and not grant["private_export"])
        or (private_capture and not grant["private_capture"])):
        return None
    return min(source["expires_at"],grant["expires_at"])
