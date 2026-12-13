"""Scoped trusted-local governance ledger, with no removal or timer execution.

A revision is operator-attested policy evidence, not legal certification.
All writes serialize at one scope row; no lock is held during external work.
"""
import hmac
import json
from uuid import UUID,uuid4,uuid5,NAMESPACE_URL
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation,LockNotAvailable,DeadlockDetected,QueryCanceled
from pydantic import ValidationError
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operator_retention import _public,_timeouts
from .memory_restore_contracts import metadata_digest
from .retention_governance_contracts import GOVERNANCE_CHANGE,GOVERNANCE_TYPES,SetRetentionPolicy
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict

FLAGS={"execution_authorized":False,"erasure_authorized":False,"erasure_confirmed":False,
       "content_deleted":False,"propagation_complete":False,"policy_enforced":False,
       "legal_compliance_verified":False,"external_authority_verified":False,
       "selection_changed":False}


def _scope_args(auth):
    return auth.user_id,auth.instance_id


def _digest(auth,change):
    return metadata_digest({"domain":"memory.retention.governance.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"change":change.model_dump(mode="json")})


def _confirm(expected,actual):
    if (type(actual) is not str or len(actual)!=64 or not actual.isascii()
            or not hmac.compare_digest(expected,actual)):
        raise PermissionDenied("exact governance confirmation required")


def _validated(auth,change):
    _authority(auth)
    if type(change) not in GOVERNANCE_TYPES:
        raise TypeError("expected exact retention governance change")
    return GOVERNANCE_CHANGE.validate_json(change.model_dump_json())


def _begin(cur,auth,*,write):
    cur.execute("SET TRANSACTION ISOLATION LEVEL "+(
        "READ COMMITTED" if write else "REPEATABLE READ READ ONLY"))
    _timeouts(cur)
    cur.execute("SET LOCAL TIME ZONE 'UTC'")
    _scope(cur,*_scope_args(auth))
    if write:
        cur.execute("""INSERT INTO memory_retention_governance_scopes(user_id,instance_id)
                       VALUES(%s,%s) ON CONFLICT DO NOTHING""",_scope_args(auth))
        cur.execute("""SELECT 1 FROM memory_retention_governance_scopes
                       WHERE user_id=%s AND instance_id=%s FOR UPDATE""",_scope_args(auth))
        if cur.fetchone() is None:
            raise VersionConflict("retention governance scope unavailable")


def _current_revision(cur,auth):
    cur.execute("""SELECT coalesce(max(revision),0) AS revision
                   FROM memory_retention_governance_revisions WHERE user_id=%s AND instance_id=%s""",
                _scope_args(auth))
    return cur.fetchone()["revision"]


def _now(cur):
    cur.execute("SELECT clock_timestamp() AS now")
    return cur.fetchone()["now"]


def _command(row):
    # Reject corrupt or untyped persisted data; never export arbitrary JSON.
    try:
        change=GOVERNANCE_CHANGE.validate_python(row["command_json"])
        from .admin_configuration import LocalConfigurationAuthority
        auth=LocalConfigurationAuthority(row["user_id"],row["instance_id"],row["principal_id"])
        if (row["request_id"]!=change.request_id or row["revision"]!=change.expected_revision+1
                or row["action"]!=change.action or row["hold_id"]!=getattr(change,"hold_id",None)
                or row["memory_id"]!=getattr(change,"memory_id",None)
                or row["approval_sha256"]!=_digest(auth,change)):
            raise ValueError("governance command metadata mismatch")
        return change
    except (ValidationError,ValueError,TypeError) as exc:
        raise VersionConflict("retention governance evidence inconsistent") from exc


def _latest_policy(cur,auth):
    cur.execute("""SELECT * FROM memory_retention_governance_revisions
                   WHERE user_id=%s AND instance_id=%s AND action='SET_POLICY'
                   ORDER BY revision DESC LIMIT 1""",_scope_args(auth))
    row=cur.fetchone()
    if row is None:
        return None,None
    change=_command(row)
    if type(change) is not SetRetentionPolicy:
        raise VersionConflict("retention policy evidence inconsistent")
    return row,change


def _latest_hold(cur,auth,hold_id):
    cur.execute("""SELECT * FROM memory_retention_governance_revisions
                   WHERE user_id=%s AND instance_id=%s AND hold_id=%s
                   ORDER BY revision DESC LIMIT 1""",(*_scope_args(auth),hold_id))
    row=cur.fetchone()
    if row is not None:
        _command(row)
    return row


def _hold_state(cur,auth,mid,*,all_targets=False):
    # Scope-wide and exact-target holds both block. A released hold is never
    # inferred from elapsed time, policy replacement, or absence of evidence.
    cur.execute("""SELECT * FROM (
        SELECT DISTINCT ON (hold_id) * FROM memory_retention_governance_revisions
        WHERE user_id=%s AND instance_id=%s AND hold_id IS NOT NULL
        ORDER BY hold_id,revision DESC
        ) h WHERE %s OR memory_id IS NULL OR memory_id=%s
        ORDER BY hold_id LIMIT 257""",(*_scope_args(auth),all_targets,mid))
    rows=cur.fetchall()
    if len(rows)>256:
        raise VersionConflict("retention hold inventory bound reached")
    for row in rows:
        _command(row)
    return rows


def _policy_assessment(cur,auth,mid,*,policy_ref,request_recorded_at,expires_at):
    revision=_current_revision(cur,auth)
    row,policy=_latest_policy(cur,auth)
    now=_now(cur)
    blockers=[]
    holds=_hold_state(cur,auth,mid)
    if any(h["action"]=="PLACE_HOLD" for h in holds):
        blockers.append("ACTIVE_RETENTION_HOLD")
    if policy is None:
        blockers.append("DEPLOYMENT_POLICY_MISSING")
    else:
        if policy.policy_ref!=policy_ref:
            blockers.append("PREPARED_POLICY_REFERENCE_CHANGED")
        if policy.mode!="ALLOW_EXACT_OWNER_REVIEW":
            blockers.append("DEPLOYMENT_POLICY_BLOCKS_REVIEW")
        if not policy.hold_inventory_reviewed:
            blockers.append("HOLD_INVENTORY_NOT_REVIEWED")
        # A new relevant hold or release requires a fresh external hold
        # assessment in a subsequent policy revision, not an implicit waiver.
        if any(h["revision"]>row["revision"] for h in holds):
            blockers.append("HOLD_ASSESSMENT_STALE")
        if not policy.residual_metadata.permits_review():
            blockers.append("SENSITIVE_METADATA_REMEDIATION_REQUIRED")
        if now>=policy.valid_until or expires_at<=now or expires_at>policy.valid_until:
            blockers.append("POLICY_OR_OWNER_REVIEW_EXPIRY_INVALID")
        if (now-request_recorded_at).total_seconds()<policy.minimum_request_age_seconds:
            blockers.append("MINIMUM_RETENTION_AGE_NOT_REACHED")
    return revision,row["revision"] if row else None,blockers


def _change_blockers(cur,auth,change,revision):
    blockers=[]
    if change.expected_revision!=revision:
        blockers.append("GOVERNANCE_REVISION_CHANGED")
    cur.execute("""SELECT 1 FROM memory_disposition_bundle_consumptions
        WHERE user_id=%s AND instance_id=%s AND request_id=%s""",(*_scope_args(auth),change.request_id))
    if cur.fetchone() is not None:
        blockers.append("BUNDLE_CONSUMPTION_IDENTITY_RESERVED")
    if change.action=="SET_POLICY":
        if change.valid_until<=_now(cur):
            blockers.append("POLICY_ALREADY_EXPIRED")
    elif change.action in ("PLACE_HOLD","RELEASE_HOLD"):
        if change.memory_id is not None:
            cur.execute("""SELECT 1 FROM memory_records WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",
                        (*_scope_args(auth),change.memory_id))
            if cur.fetchone() is None:
                raise PermissionDenied("hold target unavailable")
        prior=_latest_hold(cur,auth,change.hold_id)
        if change.action=="PLACE_HOLD":
            # Never reuse a released hold identity, even with another target.
            if prior is not None:
                blockers.append("HOLD_IDENTITY_ALREADY_RESERVED")
        elif prior is None or prior["action"]!="PLACE_HOLD" or prior["memory_id"]!=change.memory_id:
            blockers.append("EXACT_ACTIVE_HOLD_REQUIRED")
    return blockers


def _event(cur,auth,event_type,request_id,detail):
    uid,iid=_scope_args(auth)
    stream=uuid5(NAMESPACE_URL,f"persona-agent/memory-retention/{iid}")
    event=uuid4()
    cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                   VALUES(%s,%s,%s,'memory_retention') ON CONFLICT(stream_id) DO NOTHING""",(stream,uid,iid))
    cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                   WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",(stream,uid,iid))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("retention event stream unavailable")
    cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,
                  stream_id,stream_sequence,source_id,trust_level,correlation_id,payload)
                  VALUES(%s,%s,1,%s,%s,%s,%s,'retention.governance','TRUSTED_PLATFORM',%s,%s::jsonb)""",
                (event,event_type,uid,iid,stream,row["last_sequence"],request_id,
                 json.dumps({**detail,"execution_authorized":False})))
    cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)",(uuid4(),event))
    return event


def _prior(cur,auth,request_id):
    cur.execute("""SELECT * FROM memory_retention_governance_revisions
                   WHERE user_id=%s AND instance_id=%s AND request_id=%s""",
                (*_scope_args(auth),request_id))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=auth.principal_id:
        raise PermissionDenied("governance receipt unavailable")
    return row


def _receipt(row,revision,*,replayed):
    change=_command(row)
    return {"type":"memory_retention_governance_receipt",
        **_public({k:v for k,v in row.items() if k!="command_json"}),
        "change":change.model_dump(mode="json"),"current_governance_revision":revision,
        "historical_only":True,"replayed":replayed,**FLAGS}


def preview_governance_change(connection,auth,change):
    require_idle(connection)
    change=_validated(auth,change)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _begin(cur,auth,write=False)
        revision=_current_revision(cur,auth)
        blockers=_change_blockers(cur,auth,change,revision)
        return {"type":"memory_retention_governance_preview","user_id":str(auth.user_id),
                "instance_id":str(auth.instance_id),"principal_id":str(auth.principal_id),
                "current_governance_revision":revision,"change":change.model_dump(mode="json"),
                "approval_sha256":_digest(auth,change),"blockers":blockers,
                "review_recordable":not blockers,**FLAGS}


def apply_governance_change(connection,auth,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validated(auth,change)
    digest=_digest(auth,change)
    _confirm(digest,confirmed_sha256)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=True)
            revision=_current_revision(cur,auth)
            prior=_prior(cur,auth,change.request_id)
            if prior is not None:
                if prior["approval_sha256"]!=digest:
                    raise IdempotencyConflict("governance request identity reused")
                return _receipt(prior,revision,replayed=True)
            cur.execute("""SELECT 1 FROM memory_owner_disposition_authorizations
                           WHERE user_id=%s AND instance_id=%s AND request_id=%s""",
                        (*_scope_args(auth),change.request_id))
            if cur.fetchone() is not None:
                raise IdempotencyConflict("governance request identity reused")
            blockers=_change_blockers(cur,auth,change,revision)
            if blockers:
                raise VersionConflict("governance change blocked: "+",".join(blockers))
            new_revision=revision+1
            event=_event(cur,auth,"memory.retention.governance.recorded.v1",change.request_id,
                         {"revision":new_revision,"action":change.action,"approval_sha256":digest})
            if change.action=="SET_POLICY" and change.valid_until<=_now(cur):
                raise VersionConflict("policy expired before recording")
            cur.execute("""INSERT INTO memory_retention_governance_revisions
                (user_id,instance_id,revision,request_id,principal_id,action,hold_id,memory_id,
                 command_json,approval_sha256,event_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *""",
                (*_scope_args(auth),new_revision,change.request_id,auth.principal_id,change.action,
                 getattr(change,"hold_id",None),getattr(change,"memory_id",None),
                 change.model_dump_json(),digest,event))
            return _receipt(cur.fetchone(),new_revision,replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("governance request already committed") from exc
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("governance contention; reload") from exc


def read_governance_receipt(connection,auth,request_id):
    require_idle(connection)
    _authority(auth)
    if type(request_id) is not UUID:
        raise ValueError("exact governance request identity required")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _begin(cur,auth,write=False)
        row=_prior(cur,auth,request_id)
        if row is None:
            raise PermissionDenied("governance receipt unavailable")
        return _receipt(row,_current_revision(cur,auth),replayed=False)


def read_effective_governance(connection,auth):
    require_idle(connection)
    _authority(auth)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _begin(cur,auth,write=False)
        row,policy=_latest_policy(cur,auth)
        now=_now(cur)
        holds=_hold_state(cur,auth,None,all_targets=True)
        return {"type":"memory_retention_governance","user_id":str(auth.user_id),
                "instance_id":str(auth.instance_id),"governance_revision":_current_revision(cur,auth),
                "policy_revision":row["revision"] if row else None,
                "policy":policy.model_dump(mode="json") if policy else None,
                "policy_expired":policy is None or policy.valid_until<=now,
                "active_holds":[_public({k:h[k] for k in ("hold_id","memory_id","revision","recorded_at")})
                                for h in holds if h["action"]=="PLACE_HOLD"],**FLAGS}
