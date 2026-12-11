"""Private-state administration exposes only target metadata.

Content inspection stays on the separately consented F1 interface. The
authenticated primary-user exact-action facade delegates every mutation to
the appropriate owner. A target identifier never supplies read consent.
"""
from .runtime import PermissionDenied

PRIVATE_ACTIONS={
    "RETRACT_MEMORY":"MEMORY","CORRECT_MEMORY_FROM_TURN":"MEMORY",
    "REJECT_REFLECTION":"REFLECTION","DISMISS_AFFECT":"AFFECT",
    "REQUEST_MEMORY_ERASURE":"MEMORY",
}
PRIVATE_KINDS=frozenset(PRIVATE_ACTIONS.values())


def private_target(cur,identity,kind,target_id):
    uid,iid=identity.user_id,identity.instance_id
    if kind=="MEMORY":
        from .memory_read_policy import eligible_record_sql
        cur.execute(f"""SELECT memory_id AS target_id,version,record_status AS status,
                    {eligible_record_sql("m")} AS current,
                    (SELECT e.status FROM memory_erasure_requests e
                     WHERE e.user_id=m.user_id AND e.instance_id=m.instance_id
                       AND e.memory_id=m.memory_id) AS erasure_status,
                    (SELECT e.requested_version FROM memory_erasure_requests e
                     WHERE e.user_id=m.user_id AND e.instance_id=m.instance_id
                       AND e.memory_id=m.memory_id) AS erasure_requested_version
                    ,(SELECT r.review_revision FROM memory_retention_reviews r
                       WHERE r.user_id=m.user_id AND r.instance_id=m.instance_id AND r.memory_id=m.memory_id
                       ORDER BY r.review_revision DESC LIMIT 1) AS erasure_review_revision
                    ,(SELECT r.blocker FROM memory_retention_reviews r
                       WHERE r.user_id=m.user_id AND r.instance_id=m.instance_id AND r.memory_id=m.memory_id
                       ORDER BY r.review_revision DESC LIMIT 1) AS erasure_review_blocker
                    FROM memory_records m WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",
                    (uid,iid,target_id))
    elif kind=="REFLECTION":
        from .cognitive_lineage import reflection_lineage_current_sql
        cur.execute(f"""SELECT reflection_id AS target_id,review_version AS version,
                    review_status AS status,(review_status='PROPOSED' AND
                    {reflection_lineage_current_sql()}) AS current
                    FROM cognitive_reflections r WHERE user_id=%s AND instance_id=%s
                    AND reflection_id=%s""",(uid,iid,target_id))
    elif kind=="AFFECT":
        cur.execute("""SELECT a.appraisal_id AS target_id,
                       CASE WHEN d.appraisal_id IS NULL THEN 1 ELSE 2 END AS version,
                       CASE WHEN d.appraisal_id IS NULL THEN 'ESTIMATE' ELSE 'DISMISSED' END AS status
                       FROM emotion_appraisals a LEFT JOIN emotion_admin_dismissals d
                       ON a.user_id=d.user_id AND a.instance_id=d.instance_id AND a.appraisal_id=d.appraisal_id
                       WHERE a.user_id=%s AND a.instance_id=%s AND a.appraisal_id=%s
                       AND a.user_affect_label IS NOT NULL AND a.applied""",(uid,iid,target_id))
    else:
        raise PermissionDenied("private target unavailable")
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("private target unavailable")
    if kind=="AFFECT":
        from .emotion_state import current_user_affect
        cur.execute("SELECT clock_timestamp() AS now")
        cue=current_user_affect(cur,uid,iid,cur.fetchone()["now"])
        row["current"]=cue is not None and cue["appraisal_id"]==target_id
    return row


def validate_private_preview(cur,identity,change):
    """Only prove evidence identity before persisting its FK; owner validates at apply."""
    if change.action=="CORRECT_MEMORY_FROM_TURN":
        cur.execute("""SELECT 1 FROM conversation_turns WHERE user_id=%s AND instance_id=%s
                       AND conversation_id=%s AND turn_id=%s AND selection_generation=%s""",
                    (identity.user_id,identity.instance_id,identity.conversation_id,
                     change.evidence_turn_id,identity.generation))
        if cur.fetchone() is None:
            raise PermissionDenied("correction evidence unavailable")


def apply_private_change(cur,identity,change,request_id,audit):
    if change.action in ("RETRACT_MEMORY","CORRECT_MEMORY_FROM_TURN","REQUEST_MEMORY_ERASURE"):
        from .memory import _admin_memory_change_in_transaction
        return _admin_memory_change_in_transaction(cur,identity,change,request_id,audit)
    if change.action=="REJECT_REFLECTION":
        from .cognitive_engine import _reject_reflection_in_transaction
        return _reject_reflection_in_transaction(cur,identity,change,request_id,audit)
    if change.action=="DISMISS_AFFECT":
        from .emotion_state import _dismiss_affect_in_transaction
        return _dismiss_affect_in_transaction(cur,identity,change,request_id,audit)
    raise PermissionDenied("unsupported private-state change")
