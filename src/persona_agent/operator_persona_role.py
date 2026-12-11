"""Explicit trusted local definition-scoped role configuration.

Not an application or inspector action. The scope includes an audit anchor
instance belonging to the exact shared definition. No user list is disclosed.
"""
import hashlib
import hmac
import json
from uuid import UUID,uuid4,uuid5,NAMESPACE_URL
from psycopg.rows import dict_row
from .persona_role_contracts import PersonaRoleAuthority,ReplacePersonaRole
from .persona_role import role_state,role_spec
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict


def _authority(authority):
    if type(authority) is not PersonaRoleAuthority or any(type(v) is not UUID for v in (
            authority.persona_id,authority.user_id,authority.instance_id,authority.principal_id)):
        raise PermissionDenied("explicit definition operator authority required")


def _scope(cur,authority,*,write=False):
    _authority(authority)
    state=role_state(cur,authority.user_id,authority.instance_id,lock="NO KEY UPDATE" if write else "SHARE")
    if state["persona_id"]!=authority.persona_id:
        raise PermissionDenied("definition outside operator scope")
    return state


def _validate(authority,change):
    _authority(authority)
    if type(change) is not ReplacePersonaRole:
        raise TypeError("expected exact persona role replacement")
    change=ReplacePersonaRole.model_validate_json(change.model_dump_json())
    if change.persona_id!=authority.persona_id:
        raise PermissionDenied("definition outside operator scope")
    return change


def _digest(authority,change):
    return hashlib.sha256(json.dumps({
        "domain":"persona.definition.role.v1","persona_id":str(authority.persona_id),
        "audit_user_id":str(authority.user_id),"audit_instance_id":str(authority.instance_id),
        "principal_id":str(authority.principal_id),"change":change.model_dump(mode="json"),
    },sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()).hexdigest()


def _timeouts(cur):
    cur.execute("SET LOCAL lock_timeout='2s'")
    cur.execute("SET LOCAL statement_timeout='5s'")


def _view(cur,state):
    cur.execute("SELECT count(*) AS n FROM persona_instances WHERE persona_id=%s",(state["persona_id"],))
    count=cur.fetchone()["n"]
    return {"scope":"SHARED_PERSONA_DEFINITION","persona_id":str(state["persona_id"]),
            "stable_key":state["stable_key"],"revision":state["role_revision"],
            "spec":role_spec(cur,state).model_dump(mode="json"),
            "affected_instance_count":count,
            "execution_authorized":False,"selection_changed":False}


def read_role_configuration(connection,authority):
    require_idle(connection)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _timeouts(cur)
        return _view(cur,_scope(cur,authority))


def preview_role_configuration(connection,authority,change):
    require_idle(connection)
    change=_validate(authority,change)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _timeouts(cur)
        state=_scope(cur,authority)
        return {**_view(cur,state),"type":"persona_role_preview",
                "principal_id":str(authority.principal_id),"audit_user_id":str(authority.user_id),
                "audit_instance_id":str(authority.instance_id),"change":change.model_dump(mode="json"),
                "approval_sha256":_digest(authority,change),
                "expected_revision_matches":state["role_revision"]==change.expected_revision,
                "semantics":"SHARED_DEFINITION; existing authorization unchanged; older generated replies and Background epochs retired"}


def _prior(cur,authority,request_id):
    cur.execute("""SELECT * FROM persona_role_revisions WHERE persona_id=%s AND request_id=%s""",
                (authority.persona_id,request_id))
    row=cur.fetchone()
    if row is not None and (row["principal_id"],row["audit_user_id"],row["audit_instance_id"])!=(
            authority.principal_id,authority.user_id,authority.instance_id):
        raise PermissionDenied("role receipt outside operator audit scope")
    return row


def _receipt(row,state,*,replayed):
    return {"type":"persona_role_receipt","scope":"SHARED_PERSONA_DEFINITION",
            "persona_id":str(row["persona_id"]),"request_id":str(row["request_id"]),
            "principal_id":str(row["principal_id"]),"approval_sha256":row["approval_sha256"],
            "revision":row["revision"],"current_revision":state["role_revision"],
            "event_id":str(row["event_id"]),"replayed":replayed,
            "execution_authorized":False,"selection_changed":False}


def role_configuration_receipt(connection,authority,request_id):
    require_idle(connection)
    if type(request_id) is not UUID:
        raise ValueError("invalid role receipt identifier")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _timeouts(cur)
        state=_scope(cur,authority)
        row=_prior(cur,authority,request_id)
        if row is None:
            raise PermissionDenied("role receipt unavailable")
        return _receipt(row,state,replayed=True)


def apply_role_configuration(connection,authority,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(authority,change)
    digest=_digest(authority,change)
    if type(confirmed_sha256) is not str or not hmac.compare_digest(digest,confirmed_sha256):
        raise PermissionDenied("exact role configuration approval required")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _timeouts(cur)
        state=_scope(cur,authority,write=True)
        prior=_prior(cur,authority,change.request_id)
        if prior is not None:
            if prior["approval_sha256"]!=digest:
                raise IdempotencyConflict("role request reused with different content")
            return _receipt(prior,state,replayed=True)
        if state["role_revision"]!=change.expected_revision:
            raise VersionConflict("persona role revision changed")
        revision=change.expected_revision+1
        stream=uuid5(NAMESPACE_URL,f"persona-agent/persona-role/{authority.instance_id}")
        event=uuid4()
        cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                       VALUES(%s,%s,%s,'persona_role') ON CONFLICT(stream_id) DO NOTHING""",
                    (stream,authority.user_id,authority.instance_id))
        cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                       WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",
                    (stream,authority.user_id,authority.instance_id))
        sequence=cur.fetchone()
        if sequence is None:
            raise PermissionDenied("role event stream unavailable")
        detail={"persona_id":str(authority.persona_id),"previous_revision":change.expected_revision,
                "new_revision":revision,"principal_id":str(authority.principal_id),
                "approval_sha256":digest,"execution_authorized":False}
        cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,
                       stream_id,stream_sequence,source_id,trust_level,correlation_id,payload)
                       VALUES(%s,'persona.definition.role_revised.v1',1,%s,%s,%s,%s,%s,
                              'TRUSTED_PLATFORM',%s,%s::jsonb)""",
                    (event,authority.user_id,authority.instance_id,stream,sequence["last_sequence"],
                     "persona.role.operator:"+str(authority.principal_id),change.request_id,json.dumps(detail)))
        cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)",(uuid4(),event))
        cur.execute("""INSERT INTO persona_role_revisions(persona_id,revision,request_id,principal_id,
                       audit_user_id,audit_instance_id,approval_sha256,spec,event_id)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s) RETURNING *""",
                    (authority.persona_id,revision,change.request_id,authority.principal_id,
                     authority.user_id,authority.instance_id,digest,change.spec.model_dump_json(),event))
        row=cur.fetchone()
        cur.execute("""UPDATE persona_definitions SET role_revision=%s
                       WHERE id=%s AND role_revision=%s""",
                    (revision,authority.persona_id,change.expected_revision))
        if cur.rowcount!=1:
            raise VersionConflict("persona role revision changed")
        return _receipt(row,{**state,"role_revision":revision},replayed=False)
