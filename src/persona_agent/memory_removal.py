"""Non-destructive exact prepared Memory removal transaction preflight.

No DELETE, UPDATE, INSERT, DDL, activation toggle, approval digest or apply
entrypoint. The existing preparation manifest and source fences are re-read,
not taken from a caller's count list. Physical and other-owner copies remain
unresolved even when every direct owner prerequisite matches.
"""
from collections import Counter
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operator_retention import _latest,_timeouts
from .memory_erasure_preparation import _assessment,MANIFEST_VERSION
from .memory_erasure_preparation_contracts import PrepareMemoryErasure
from .memory_removal_contracts import (MemoryRemovalPlanRequest,DirectMemoryRemovalCounts,
    CONTRACT_VERSION,REMOVAL_SEQUENCE)
from .runtime import PermissionDenied,VersionConflict

# All incoming FK edges to the eight direct removal targets, identified by
# ordered columns rather than generated names. Any new/changed edge requires
# review, even if it currently references zero rows. No cascade assumptions.
_PARENT=("memory_id","user_id","instance_id")
_REV=("memory_id","version")
_COMPONENT=("memory_id","version","position","user_id","instance_id")
_EXPECTED_FKS=(
    ("memory_revisions",_PARENT,"memory_records",_PARENT),
    ("memory_claim_support",_PARENT,"memory_records",_PARENT),
    ("memory_meaning_components",_PARENT,"memory_records",_PARENT),
    ("memory_extraction_candidates",("target_memory_id","user_id","instance_id"),"memory_records",_PARENT),
    ("memory_model_candidates",("approved_memory_id","user_id","instance_id"),"memory_records",_PARENT),
    ("memory_entity_evidence_links",_PARENT,"memory_records",_PARENT),
    ("memory_erasure_requests",_PARENT,"memory_records",_PARENT),
    ("memory_claim_support",_REV,"memory_revisions",_REV),
    ("memory_meaning_components",_REV,"memory_revisions",_REV),
    ("memory_entity_evidence_links",("memory_id","memory_version"),"memory_revisions",_REV),
    ("memory_meaning_associations",_COMPONENT,"memory_meaning_components",_COMPONENT),
)
_TARGETS=tuple(relation for relation,_ in REMOVAL_SEQUENCE)
_CATALOG_LIMIT=64
_EXTERNAL_BLOCKERS=(
    "DESTRUCTIVE_ACTIVATION_DISABLED",
    "DEPLOYMENT_POLICY_AND_HOLDS_NOT_VERIFIED",
    "SHARED_UNLINKED_AND_TRANSITIVE_COPIES_UNRESOLVED",
    "CANDIDATE_AND_ENTITY_HISTORY_DISPOSITION_NOT_APPROVED",
    "AUDIT_FINGERPRINT_AND_EVENT_REPLAY_CONTRACT_MISSING",
    "RESTORE_PROVIDER_AND_PHYSICAL_COPY_EVIDENCE_MISSING",
    "FRESH_DESTRUCTIVE_AUTHORIZATION_REQUIRED",
)

def _fk_contract(cur):
    # Resolve using the same search path as the existing owner queries.
    # Require the known source relation OID, not just a matching table name
    # in a different schema. Catalog names/column identities only.
    cur.execute("""SELECT src.relname AS source_relation,dst.relname AS target_relation,
                    c.conrelid=to_regclass(src.relname) AS source_resolves,
                    c.confrelid=to_regclass(dst.relname) AS target_resolves,
                    ARRAY(SELECT a.attname::text FROM unnest(c.conkey) WITH ORDINALITY AS k(num,pos)
                          JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.num
                          ORDER BY k.pos) AS source_columns,
                    ARRAY(SELECT a.attname::text FROM unnest(c.confkey) WITH ORDINALITY AS k(num,pos)
                          JOIN pg_attribute a ON a.attrelid=c.confrelid AND a.attnum=k.num
                          ORDER BY k.pos) AS target_columns,
                    c.convalidated AS validated,c.confdeltype::text AS on_delete,c.confupdtype::text AS on_update
                   FROM pg_constraint c
                   JOIN pg_class src ON src.oid=c.conrelid
                   JOIN pg_class dst ON dst.oid=c.confrelid
                   WHERE c.contype='f' AND c.confrelid IN
                       (SELECT to_regclass(n) FROM unnest(%s::text[]) AS names(n))
                   ORDER BY c.oid LIMIT %s""",(list(_TARGETS),_CATALOG_LIMIT+1))
    rows=cur.fetchall()
    actual=Counter()
    unexpected=0
    for row in rows[:_CATALOG_LIMIT]:
        key=(row["source_relation"],tuple(row["source_columns"]),
             row["target_relation"],tuple(row["target_columns"]))
        if (row["source_resolves"] is not True or row["target_resolves"] is not True
                or row["validated"] is not True or row["on_delete"]!="a" or row["on_update"]!="a"
                or key not in _EXPECTED_FKS):
            unexpected+=1
        else:
            actual[key]+=1
    expected=Counter(_EXPECTED_FKS)
    missing=sum((expected-actual).values())
    unexpected+=sum((actual-expected).values())
    return {"matches":not missing and not unexpected and len(rows)<=_CATALOG_LIMIT,
            "known_edges":sum((actual & expected).values()),"missing_edges":missing,
            "unexpected_edges_lower_bound":unexpected,"observed_edges_lower_bound":len(rows),
            "truncated":len(rows)>_CATALOG_LIMIT}

def _activation_guards(cur):
    cur.execute("""SELECT c.conrelid=to_regclass('memory_records') AS parent,
                           c.conname,c.convalidated,
                           pg_get_expr(c.conbin,c.conrelid) AS expression
                    FROM pg_constraint c WHERE c.contype='c' AND
                    ((c.conrelid=to_regclass('memory_records') AND
                      c.conname='memory_records_tombstone_activation_disabled')
                     OR (c.conrelid=to_regclass('memory_revisions') AND
                         c.conname='memory_revisions_tombstone_activation_disabled'))""")
    rows=cur.fetchall()
    # PostgreSQL may add parenthesis and an explicit text cast.
    return (len(rows)==2 and {r["parent"] for r in rows}=={True,False}
            and all(r["convalidated"] is True and
                "".join(r["expression"].split()).replace("(","").replace(")","").replace("::text","")
                =="content_state='PRESENT'" for r in rows))

def _audit_activation_guards(cur):
    # The v1 restore and removal contracts remain strictly pre-activation.
    cur.execute("""SELECT c.conname,c.convalidated,pg_get_expr(c.conbin,c.conrelid) AS expression
                   FROM pg_constraint c WHERE c.contype='c' AND
                   ((c.conrelid=to_regclass('command_receipts') AND
                     c.conname='memory_receipts_retirement_activation_disabled')
                    OR (c.conrelid=to_regclass('memory_candidate_audit') AND
                        c.conname='memory_candidate_audit_activation_disabled')
                    OR (c.conrelid=to_regclass('events') AND
                        c.conname IN ('memory_journal_retirement_activation_disabled',
                                      'memory_journal_payload_activation_disabled'))
                    OR (c.conrelid=to_regclass('event_deliveries') AND
                        c.conname='memory_delivery_terminal_activation_disabled')
                    OR (c.conrelid=to_regclass('outbox') AND
                        c.conname='memory_outbox_terminal_activation_disabled'))""")
    rows=cur.fetchall()
    expected={"memory_receipts_retirement_activation_disabled":"memory_replay_state='LIVE'",
              "memory_candidate_audit_activation_disabled":"false",
              "memory_journal_retirement_activation_disabled":"memory_replay_state='LIVE'",
              "memory_journal_payload_activation_disabled":"memory_payload_state='PRESENT'",
              "memory_delivery_terminal_activation_disabled":"status<>'RETIRED'",
              "memory_outbox_terminal_activation_disabled":"retired_atISNULL"}
    return (len(rows)==6 and {r["conname"] for r in rows}==set(expected)
            and all(r["convalidated"] is True and
                "".join(r["expression"].split()).replace("(","").replace(")","").replace("::text","")
                ==expected[r["conname"]] for r in rows))


def _journal_inventory(cur,uid,iid,mid):
    # Count exact top-level owner matches; never return result_json,
    # request_fingerprint, event payloads, source labels or raw text.
    counts={}
    for name,query in (
        ("memory_write_receipts", """SELECT 1 FROM command_receipts
          WHERE user_id=%s AND instance_id=%s AND result_json->>'memory_id'=%s::text
          AND command_type IN ('memory.admit.v1','memory.amend.v1','memory.admin.amend.v1')"""),
        ("other_receipts_with_memory_id", """SELECT 1 FROM command_receipts
          WHERE user_id=%s AND instance_id=%s AND result_json->>'memory_id'=%s::text
          AND command_type NOT IN ('memory.admit.v1','memory.amend.v1','memory.admin.amend.v1')"""),
        ("events_with_memory_id", """SELECT 1 FROM events
          WHERE user_id=%s AND instance_id=%s AND payload->>'memory_id'=%s::text"""),
    ):
        cur.execute("SELECT count(*) AS n FROM ("+query+" LIMIT 257) bounded",(uid,iid,mid))
        n=cur.fetchone()["n"]
        counts[name]={"observed_count_lower_bound":n,"truncated":n>256}
    return counts

def preview_memory_removal_transaction(connection,authority,request):
    require_idle(connection)
    _authority(authority)
    if type(request) is not MemoryRemovalPlanRequest:
        raise TypeError("expected exact Memory removal plan request")
    request=MemoryRemovalPlanRequest.model_validate_json(request.model_dump_json())
    uid,iid=authority.user_id,authority.instance_id
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            _scope(cur,uid,iid)
            args=(uid,iid,request.memory_id,request.erasure_request_id,request.requested_version,
                  request.preparation_request_id)
            cur.execute("""SELECT p.*,e.status AS erasure_status
                           FROM memory_erasure_preparations p JOIN memory_erasure_requests e
                             ON e.user_id=p.user_id AND e.instance_id=p.instance_id AND e.memory_id=p.memory_id
                             AND e.request_id=p.erasure_request_id AND e.requested_version=p.requested_version
                           WHERE p.user_id=%s AND p.instance_id=%s AND p.memory_id=%s
                             AND p.erasure_request_id=%s AND p.requested_version=%s AND p.request_id=%s""",args)
            prep=cur.fetchone()
            if prep is None or prep["erasure_status"]!="PENDING_RETENTION_REVIEW":
                raise PermissionDenied("exact prepared Memory request unavailable")
            cur.execute("""SELECT version,record_status,source_turn_id,content_state FROM memory_records
                           WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",args[:3])
            target=cur.fetchone()
            if target is None:
                raise PermissionDenied("Memory target unavailable")
            cur.execute("""SELECT revision FROM historical_recall_revisions
                           WHERE user_id=%s AND instance_id=%s""",args[:2])
            row=cur.fetchone()
            if row is None:
                raise VersionConflict("historical revision unavailable")
            revision=row["revision"]
            review=_latest(cur,authority,request.memory_id)
            # Reuse v1 manifest semantics, excluding only the intentional
            # already-prepared blocker. Fresh historical revision pins this
            # snapshot; it need not equal the original preparation fence.
            change=PrepareMemoryErasure(request_id=prep["request_id"],memory_id=request.memory_id,
                erasure_request_id=request.erasure_request_id,requested_version=request.requested_version,
                expected_review_revision=prep["review_revision"],
                expected_historical_revision=request.expected_historical_revision,
                policy_ref=prep["policy_ref"],inventory_ref=prep["inventory_ref"],
                authorization_ref=prep["authorization_ref"],action="PREPARE_MEMORY_ERASURE",
                identity_disposition="RESERVE_EXISTING_IDENTITY")
            assessment=_assessment(cur,authority,change,target,revision,review)
            blockers=[b for b in assessment["blockers"] if b!="IDENTITY_ALREADY_PREPARED"]
            if request.expected_review_revision!=review["review_revision"]:
                blockers.append("REQUEST_REVIEW_REVISION_CHANGED")
            if revision<prep["fence_revision"]:
                blockers.append("PREPARATION_FENCE_NOT_OBSERVED")
            manifest_matches=(prep["manifest_version"]==MANIFEST_VERSION
                and prep["manifest_sha256"]==assessment["manifest_sha256"]
                and prep["owner_counts"]==assessment["owner_counts"]
                and prep["source_count"]==assessment["source_count"]
                and assessment["identity_already_prepared"] is True
                and not assessment["truncated_surfaces"])
            if not manifest_matches:
                blockers.append("PREPARED_OWNER_MANIFEST_CHANGED")
            cur.execute("""SELECT EXISTS(SELECT 1 FROM memory_revisions
                           WHERE user_id=%s AND instance_id=%s AND memory_id=%s
                             AND content_state<>'PRESENT') AS changed""",args[:3])
            if cur.fetchone()["changed"]:
                blockers.append("REVISION_CONTENT_STATE_CHANGED")
            fk=_fk_contract(cur)
            if not fk["matches"]:
                blockers.append("INCOMING_FOREIGN_KEY_CONTRACT_CHANGED")
            guards=_activation_guards(cur)
            audit_guards=_audit_activation_guards(cur)
            if not (guards and audit_guards):
                blockers.append("EXPECTED_ACTIVATION_GUARDS_NOT_VERIFIED")
            # Produce exact cardinalities only for a matching, bounded owner
            # manifest and current pinned state. Even then this is not ready
            # for destructive execution, nor an approval token.
            steps=()
            if not blockers:
                counts=DirectMemoryRemovalCounts.model_validate(assessment["owner_counts"])
                steps=counts.sequence()
            journal=_journal_inventory(cur,uid,iid,request.memory_id)
            return {"type":"memory_removal_transaction_preview","contract_version":CONTRACT_VERSION,
                "user_id":str(uid),"instance_id":str(iid),"principal_id":str(authority.principal_id),
                "request":request.model_dump(mode="json"),"current_historical_revision":revision,
                "current_review_revision":review["review_revision"],"preparation_fence_revision":prep["fence_revision"],
                "prepared_manifest_matches":manifest_matches,"owner_prerequisites_match":not blockers,
                "owner_counts_lower_bounds":assessment["owner_counts"],
                "truncated_surfaces":assessment["truncated_surfaces"],
                "source_count":assessment["source_count"],"foreign_key_contract":fk,
                "activation_guards_present":guards and audit_guards,"proposed_steps":list(steps),
                "known_journal_copies":journal,"owner_blockers":blockers,
                "remaining_activation_blockers":list(_EXTERNAL_BLOCKERS),
                "read_only":True,"ready_to_execute":False,"erasure_authorized":False,
                "execution_authorized":False,"erasure_confirmed":False,"propagation_complete":False,
                "content_deleted":False,"selection_changed":False,"policy_enforced":False,
                "inventory_complete":False,
                "semantics":"PROPOSED_DIRECT_OWNER_SEQUENCE_ONLY; no deletion, no receipt, no approval token"}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("Memory removal transaction preflight unavailable; reload") from exc
