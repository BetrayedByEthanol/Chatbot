"""Fixed trusted-local reconciliation surface, never an application action.

The operator independently verifies a provider outcome and supplies an opaque
evidence reference. The system does not validate the provider's external truth
or rerun the effect. P0 alone settles the quarantined operation.
"""
import hashlib
import hmac
import json
from uuid import UUID
from typing import Literal
from pydantic import Field
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation,LockNotAvailable,DeadlockDetected,QueryCanceled

from .admin_configuration import _authority
from .model_registry_contracts import Contract
from .model_registry import _scope
from .operation_contracts import require_idle,InvalidOperation,StaleOperation
from .operation_control import _reconcile_unknown_in_transaction
from .lifecycle import TrustedPlatformActor
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict


class ReconcileChange(Contract):
    request_id:UUID
    operation_id:UUID
    expected_version:int=Field(ge=0,le=2**63-2,strict=True)
    outcome:Literal["CONFIRMED","FAILED"]
    evidence_id:UUID  # pointer into operator's external evidence inventory, never raw evidence


def _validate(authority,change):
    _authority(authority)
    if type(change) is not ReconcileChange:
        raise TypeError("expected reconciliation command")
    return ReconcileChange.model_validate_json(change.model_dump_json())


def _digest(authority,change):
    envelope={"domain":"operator.reconciliation.v1","user_id":str(authority.user_id),
        "instance_id":str(authority.instance_id),"principal_id":str(authority.principal_id),
        "change":change.model_dump(mode="json")}
    return hashlib.sha256(json.dumps(envelope,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def _target(cur,authority,operation_id,*,lock=False):
    cur.execute("""SELECT operation_id,version,status,effect_class,effect_status,
                   claim_generation,selection_generation,attempt_count
                   FROM operations WHERE user_id=%s AND instance_id=%s AND operation_id=%s"""+
                   (" FOR UPDATE" if lock else ""),
                (authority.user_id,authority.instance_id,operation_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("operation unavailable")
    return dict(row)


def _public(row):
    return {k:str(v) if isinstance(v,UUID) else v for k,v in row.items()}


def _timeouts(cur):
    cur.execute("SET LOCAL lock_timeout='2s'")
    cur.execute("SET LOCAL statement_timeout='5s'")


def list_unknown(connection,authority,*,after=None,limit=50):
    require_idle(connection)
    _authority(authority)
    if (after is not None and type(after) is not UUID) or type(limit) is not int or not 1<=limit<=100:
        raise ValueError("invalid reconciliation page")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _timeouts(cur)
        _scope(cur,authority.user_id,authority.instance_id)
        cur.execute("""SELECT operation_id,version,status,effect_class,effect_status,claim_generation,
                       selection_generation,attempt_count FROM operations
                       WHERE user_id=%s AND instance_id=%s AND status='OUTCOME_UNKNOWN'
                       AND effect_class='EXTERNAL' AND effect_status='UNKNOWN'
                       AND (%s::uuid IS NULL OR operation_id>%s)
                       ORDER BY operation_id LIMIT %s""",(authority.user_id,authority.instance_id,after,after,limit+1))
        rows=cur.fetchall()
        return {"type":"operator_unknown_operations","user_id":str(authority.user_id),
                "instance_id":str(authority.instance_id),"records":[_public(r) for r in rows[:limit]],
                "next_after":str(rows[limit-1]["operation_id"]) if len(rows)>limit else None,
                "execution_authorized":False,"selection_changed":False}


def preview_reconciliation(connection,authority,change):
    require_idle(connection)
    change=_validate(authority,change)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _timeouts(cur)
        _scope(cur,authority.user_id,authority.instance_id)
        target=_target(cur,authority,change.operation_id)
        return {"type":"operator_reconciliation_preview","user_id":str(authority.user_id),
                "instance_id":str(authority.instance_id),"principal_id":str(authority.principal_id),
                "change":change.model_dump(mode="json"),"target":_public(target),
                "approval_sha256":_digest(authority,change),
                "expected_version_matches":target["version"]==change.expected_version,
                "eligible":target["status"]=="OUTCOME_UNKNOWN" and target["effect_class"]=="EXTERNAL"
                    and target["effect_status"]=="UNKNOWN",
                "semantics":"OPERATOR_ATTESTATION; independently verify provider outcome and evidence; never retry",
                "execution_authorized":False}


def _prior(cur,authority,request_id):
    cur.execute("""SELECT * FROM operator_reconciliation_receipts WHERE user_id=%s
                   AND instance_id=%s AND request_id=%s""",
                (authority.user_id,authority.instance_id,request_id))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=authority.principal_id:
        raise PermissionDenied("reconciliation receipt unavailable")
    return row


def _receipt(row,*,replayed):
    return {"type":"operator_reconciliation_receipt",
            **_public({k:row[k] for k in ("request_id","user_id","instance_id","principal_id","operation_id",
                "expected_version","result_version","result_status","outcome","evidence_id","event_id","approval_sha256")}),
            "replayed":replayed,"execution_authorized":False,"selection_changed":False,
            "evidence_semantics":"OPERATOR_ATTESTED_REFERENCE; provider evidence not independently verified by application"}


def read_reconciliation_receipt(connection,authority,request_id):
    require_idle(connection)
    _authority(authority)
    if type(request_id) is not UUID:
        raise ValueError("invalid reconciliation request")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _timeouts(cur)
        _scope(cur,authority.user_id,authority.instance_id)
        row=_prior(cur,authority,request_id)
        if row is None:
            raise PermissionDenied("reconciliation receipt unavailable")
        return _receipt(row,replayed=False)


def apply_reconciliation(connection,authority,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(authority,change)
    digest=_digest(authority,change)
    if type(confirmed_sha256) is not str or len(confirmed_sha256)!=64 or not confirmed_sha256.isascii() or not hmac.compare_digest(digest,confirmed_sha256):
        raise PermissionDenied("exact reconciliation approval required")
    uid,iid=authority.user_id,authority.instance_id
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _timeouts(cur)
            _scope(cur,uid,iid)
            # P0 row lock serializes versioned settlement and replay. No
            # selection lock or provider work: historical quarantine may be
            # reconciled for an inactive instance without activating it.
            target=_target(cur,authority,change.operation_id,lock=True)
            row=_prior(cur,authority,change.request_id)
            if row is not None:
                if row["approval_sha256"]!=digest:
                    raise IdempotencyConflict("reconciliation request reused")
                return _receipt(row,replayed=True)
            if target["version"]!=change.expected_version:
                raise VersionConflict("operation version changed")
            if target["status"]!="OUTCOME_UNKNOWN" or target["effect_class"]!="EXTERNAL" or target["effect_status"]!="UNKNOWN":
                raise VersionConflict("operation is not a quarantined external effect")
            status,event,version=_reconcile_unknown_in_transaction(cur,
                TrustedPlatformActor(user_id=uid,source_id=f"operator-reconciliation:{authority.principal_id}"),
                change.operation_id,confirmed=change.outcome=="CONFIRMED",
                evidence_ref=f"provider-evidence:{change.evidence_id}",instance_id=iid,
                expected_version=change.expected_version,audit={"request_id":str(change.request_id),
                    "approval_sha256":digest,"operator_principal_id":str(authority.principal_id),
                    "expected_version":change.expected_version,"evidence_semantics":"OPERATOR_ATTESTED"})
            cur.execute("""INSERT INTO operator_reconciliation_receipts(user_id,instance_id,principal_id,
                request_id,operation_id,expected_version,result_version,result_status,outcome,evidence_id,
                event_id,approval_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (uid,iid,authority.principal_id,change.request_id,change.operation_id,
                 change.expected_version,version,status.value,change.outcome,change.evidence_id,event,digest))
            return _receipt(cur.fetchone(),replayed=False)
    except UniqueViolation as exc:
        # A concurrent reuse for a different operation rolls back settlement.
        raise IdempotencyConflict("reconciliation request already committed") from exc
    except (InvalidOperation,StaleOperation,LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("reconciliation target changed or unavailable") from exc
