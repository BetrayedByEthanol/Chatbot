"""Fixed retention schema evidence. No schema mutation or startup release."""
from .memory_restore_contracts import metadata_digest

# Activation CHECKs may be absent in reserved post-activation verification.
# A present but modified/unvalidated CHECK is never treated as equivalent.
_ACTIVATION=(
    ("memory_records","memory_records_tombstone_activation_disabled","content_state='PRESENT'"),
    ("memory_revisions","memory_revisions_tombstone_activation_disabled","content_state='PRESENT'"),
    ("command_receipts","memory_receipts_retirement_activation_disabled","memory_replay_state='LIVE'"),
    ("memory_candidate_audit","memory_candidate_audit_activation_disabled","false"),
    ("events","memory_journal_retirement_activation_disabled","memory_replay_state='LIVE'"),
    ("events","memory_journal_payload_activation_disabled","memory_payload_state='PRESENT'"),
    ("event_deliveries","memory_delivery_terminal_activation_disabled","status<>'RETIRED'"),
    ("outbox","memory_outbox_terminal_activation_disabled","retired_atISNULL"),
)
_SHAPES=(
    ("memory_records","memory_records_content_shape"),
    ("memory_revisions","memory_revisions_content_shape"),
    ("command_receipts","memory_receipts_replay_shape"),
    ("memory_candidate_identities","memory_candidate_identities_pkey"),
    ("memory_candidate_audit","memory_candidate_audit_identity_fk"),
    ("events","memory_journal_replay_shape"),
    ("events","memory_journal_prepared_target_fk"),
    ("events","memory_journal_payload_shape"),
    ("event_deliveries","event_deliveries_status_check"),
    ("event_deliveries","memory_delivery_terminal_shape"),
    ("outbox","memory_outbox_terminal_shape"),
)
_TRIGGERS=(
    ("memory_source_withdrawals","immutable_memory_source_withdrawals","protect_private_admin_evidence"),
    ("memory_erasure_preparations","immutable_memory_erasure_preparation","protect_private_admin_evidence"),
    ("memory_erasure_preparations","memory_erasure_preparation_fence","check_memory_erasure_preparation_fence"),
    ("memory_records","fence_pending_memory_erasure_revision","fence_pending_memory_erasure_revision"),
    ("memory_records","withdrawn_memory_record_write","fence_withdrawn_memory_source_write"),
    ("memory_revisions","withdrawn_memory_revision_write","fence_withdrawn_memory_source_write"),
    ("memory_claim_support","withdrawn_memory_support_write","fence_withdrawn_memory_source_write"),
    ("memory_extraction_candidates","withdrawn_memory_candidate_write","fence_withdrawn_memory_source_write"),
    ("memory_model_candidates","withdrawn_memory_model_candidate_write","fence_withdrawn_memory_source_write"),
    ("memory_entity_revisions","withdrawn_entity_revision_write","fence_withdrawn_memory_source_write"),
    ("memory_entity_relationship_revisions","withdrawn_entity_relationship_write","fence_withdrawn_memory_source_write"),
    ("memory_entity_evidence_links","withdrawn_entity_evidence_write","fence_withdrawn_memory_source_write"),
    ("memory_records","immutable_content_free_memory_record","protect_content_free_memory_identity"),
    ("memory_revisions","immutable_content_free_memory_revision","protect_content_free_memory_identity"),
    ("command_receipts","immutable_retired_memory_receipt","protect_retired_memory_receipt"),
    ("memory_candidate_audit","immutable_memory_candidate_audit","protect_private_admin_evidence"),
    ("memory_candidate_audit","exact_memory_candidate_audit","validate_memory_candidate_audit"),
    ("memory_candidate_identities","immutable_memory_candidate_identity","protect_private_admin_evidence"),
    ("memory_extraction_candidates","reserve_explicit_candidate_identity","reserve_memory_candidate_identity"),
    ("memory_model_candidates","reserve_model_candidate_identity","reserve_memory_candidate_identity"),
    ("memory_extraction_candidates","protect_explicit_candidate_identity","protect_memory_candidate_identity"),
    ("memory_model_candidates","protect_model_candidate_identity","protect_memory_candidate_identity"),
    ("events","protect_memory_journal_replay","protect_memory_journal_replay"),
    ("event_deliveries","fence_retired_event_delivery","fence_terminal_delivery_write"),
    ("outbox","fence_retired_event_outbox","fence_terminal_outbox_write"),
)+tuple((relation,"prepared_copy_fence_"+relation,"fence_prepared_memory_copy") for relation in (
    "memory_revisions","memory_claim_support","memory_meaning_components","memory_meaning_associations",
    "memory_extraction_candidates","memory_model_candidates","memory_entity_evidence_links"))
_FUNCTIONS=(
    "source_not_withdrawn(uuid,uuid,uuid)",
    "require_unprepared_memory_copy(uuid,uuid,uuid)",
    "memory_direct_journal_event(uuid,uuid,uuid,uuid)",
    "memory_journal_payload_shape_matches(uuid,uuid,uuid,uuid)",
    "require_live_journal_event(uuid)",
    "require_retired_journal_event(uuid,uuid)",
)


def _normalize_check(value):
    return "".join(value.split()).replace("(","").replace(")","").replace("::text","")


def retention_schema_evidence(cur):
    """Bounded named projections, stable across OIDs; hash definitions only.

    Presence/validity is checked locally; exact definition comparison requires
    an independently retained trusted v2 checkpoint. Not a full schema audit.
    """
    evidence=[]
    blockers=set()
    checks=[(table,name) for table,name,_ in _ACTIVATION]+list(_SHAPES)
    cur.execute("""SELECT requested.rel,requested.name,c.convalidated,
                          pg_get_constraintdef(c.oid) AS definition,
                          CASE WHEN c.contype='c' THEN pg_get_expr(c.conbin,c.conrelid) END AS expression
                   FROM unnest(%s::text[],%s::text[]) AS requested(rel,name)
                   LEFT JOIN pg_constraint c ON c.conrelid=to_regclass(requested.rel)
                     AND c.conname=requested.name ORDER BY requested.rel,requested.name""",
                ([x[0] for x in checks],[x[1] for x in checks]))
    rows=cur.fetchall()
    activation={(table,name):expected for table,name,expected in _ACTIVATION}
    if len(rows)!=len(checks):
        blockers.add("RETENTION_SCHEMA_CONSTRAINTS_INCONSISTENT")
    for row in rows:
        key=(row["rel"],row["name"])
        present=row["definition"] is not None
        if key in activation:
            if present and (row["convalidated"] is not True or row["expression"] is None
                            or _normalize_check(row["expression"])!=activation[key]):
                blockers.add("RETENTION_ACTIVATION_GUARD_INCONSISTENT")
        elif not present or row["convalidated"] is not True:
            blockers.add("RETENTION_SCHEMA_CONSTRAINTS_INCONSISTENT")
        evidence.append({"kind":"constraint","relation":key[0],"name":key[1],
            "present":present,"validated":row["convalidated"],
            "definition_sha256":metadata_digest(row["definition"]) if present else None})
    cur.execute("""SELECT requested.rel,requested.name,requested.function_name,
                          t.tgenabled::text AS enabled,p.proname,
                          pg_get_triggerdef(t.oid) AS definition,
                          pg_get_functiondef(p.oid) AS function_definition
                   FROM unnest(%s::text[],%s::text[],%s::text[]) AS requested(rel,name,function_name)
                   LEFT JOIN pg_trigger t ON t.tgrelid=to_regclass(requested.rel)
                     AND t.tgname=requested.name AND NOT t.tgisinternal
                   LEFT JOIN pg_proc p ON p.oid=t.tgfoid
                   ORDER BY requested.rel,requested.name""",
                ([x[0] for x in _TRIGGERS],[x[1] for x in _TRIGGERS],[x[2] for x in _TRIGGERS]))
    rows=cur.fetchall()
    if len(rows)!=len(_TRIGGERS):
        blockers.add("RETENTION_SCHEMA_TRIGGERS_INCONSISTENT")
    for row in rows:
        if (row["enabled"] not in ("O","A") or row["proname"]!=row["function_name"]
                or row["definition"] is None or row["function_definition"] is None):
            blockers.add("RETENTION_SCHEMA_TRIGGERS_INCONSISTENT")
        evidence.append({"kind":"trigger","relation":row["rel"],"name":row["name"],
            "enabled":row["enabled"],"definition_sha256":metadata_digest(row["definition"]),
            "function_sha256":metadata_digest(row["function_definition"])})
    cur.execute("""SELECT name,pg_get_functiondef(to_regprocedure(name)) AS definition
                   FROM unnest(%s::text[]) AS names(name) ORDER BY name""",(list(_FUNCTIONS),))
    for row in cur.fetchall():
        if row["definition"] is None:
            blockers.add("RETENTION_SCHEMA_FUNCTIONS_INCONSISTENT")
        evidence.append({"kind":"function","name":row["name"],
                         "definition_sha256":metadata_digest(row["definition"])})
    cur.execute("SELECT current_setting('session_replication_role') AS role")
    if cur.fetchone()["role"]!="origin":
        blockers.add("RETENTION_SCHEMA_REPLICATION_ROLE_UNSAFE")
    return evidence,sorted(blockers)
