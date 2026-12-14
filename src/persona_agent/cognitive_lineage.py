"""Cognition-owned interpretation eligibility, using Memory-owned source policy.

No new evidence or execution authority. The fixed r alias denotes a scoped
reflection; the whole model-visible pass is its conservative dependency.
"""
from .memory_read_policy import eligible_summary_turn_sql
from .meta_episodic import episode_dependencies_current_sql


def _direct_reflection_lineage_sql(alias: str) -> str:
    """Fixed internal alias; validate one model-visible pass."""
    return f"""EXISTS (
        SELECT 1 FROM cognitive_jobs j
        WHERE j.operation_id={alias}.operation_id AND j.user_id={alias}.user_id
          AND j.instance_id={alias}.instance_id AND j.conversation_id={alias}.conversation_id
          AND j.committed_at IS NOT NULL
          AND j.source_turn_ids IS NOT NULL
          AND j.source_episode_ids IS NOT NULL
          AND j.source_episode_hashes IS NOT NULL
          AND j.source_digest IS NOT NULL
          AND {alias}.evidence_turn_id=ANY(j.source_turn_ids)
          AND (SELECT count(*) FROM conversation_turns t
               WHERE t.user_id=j.user_id AND t.instance_id=j.instance_id
                 AND t.conversation_id=j.conversation_id
                 AND t.turn_id=ANY(j.source_turn_ids)
                 AND t.sequence BETWEEN j.start_sequence AND j.end_sequence
                 AND {eligible_summary_turn_sql()})=cardinality(j.source_turn_ids)
          AND {episode_dependencies_current_sql()}
    )"""


def reflection_lineage_current_sql(alias: str="r", *, reserve_child: bool=False) -> str:
    """Current direct evidence plus every known related-reflection ancestor.

    Missing, cyclic, cross-scope or overlong ancestry fails closed. A
    superseded ancestor can remain historical evidence, but an explicitly
    rejected reflection (including the selected row itself) is not eligible.
    For repeat-parent selection, reserve one node for the prospective child;
    a complete 256-node chain is still valid for ordinary historical reads.
    """
    if alias not in ("r","prior"):
        raise ValueError("invalid reflection alias")
    # Migration 0153 bounds cognitive_reflection_ancestry to 256 nodes.
    # Require a reachable root in both modes; a parent must additionally
    # leave room for the new child. Keep this bound aligned with the SQL
    # function's traversal cap.
    root_check=("HAVING bool_or(ca.related_reflection_id IS NULL) AND count(*)<256"
                if reserve_child else "WHERE ca.related_reflection_id IS NULL")
    return f"""({alias}.review_status<>'REJECTED' AND {_direct_reflection_lineage_sql(alias)} AND (
        {alias}.related_reflection_id IS NULL OR (
            EXISTS(SELECT 1 FROM cognitive_reflection_ancestry(
                {alias}.user_id,{alias}.instance_id,{alias}.reflection_id) ca
                {root_check})
            AND NOT EXISTS(
                SELECT 1 FROM cognitive_reflection_ancestry(
                    {alias}.user_id,{alias}.instance_id,{alias}.reflection_id) ca
                JOIN cognitive_reflections ancestor ON ancestor.reflection_id=ca.reflection_id
                  AND ancestor.user_id={alias}.user_id AND ancestor.instance_id={alias}.instance_id
                WHERE ca.reflection_id<>{alias}.reflection_id
                  AND (ancestor.review_status='REJECTED'
                    OR NOT {_direct_reflection_lineage_sql("ancestor")})
            )
        )
    ))"""


def _reject_withdrawn_reflection(cur,user_id,instance_id,reflection_id,memory_id,expected_version,*,apply=False):
    """Cognition owner rejects only an exact proven withdrawn dependency.

    Preserve the original content, source links, and historical intention
    states; all live intention reads continue through the reflection gate.
    """
    from .memory_read_policy import capture_historical_read_fence,require_historical_read_fence
    from .runtime import VersionConflict
    cur.execute("""SELECT review_version,review_status FROM cognitive_reflections
        WHERE user_id=%s AND instance_id=%s AND reflection_id=%s"""
        +(" FOR UPDATE NOWAIT" if apply else ""),(user_id,instance_id,reflection_id))
    row=cur.fetchone()
    if row is None or row["review_version"]!=expected_version or row["review_status"]!="PROPOSED":
        raise VersionConflict("reflection review changed or is not proposed")
    fence=capture_historical_read_fence(cur,user_id,instance_id)
    cur.execute("""SELECT EXISTS(SELECT 1 FROM cognitive_reflection_ancestry(%s,%s,%s) a
        WHERE a.related_reflection_id IS NULL)
        AND cognitive_reflection_withdrawn_dependency(%s,%s,%s,%s) AS linked""",
        (user_id,instance_id,reflection_id,user_id,instance_id,reflection_id,memory_id))
    if not cur.fetchone()["linked"]:
        raise VersionConflict("reflection has no complete exact withdrawn target dependency")
    if apply:
        require_historical_read_fence(cur,user_id,instance_id,fence)
        cur.execute("""UPDATE cognitive_reflections SET review_status='REJECTED'
            WHERE user_id=%s AND instance_id=%s AND reflection_id=%s
              AND review_version=%s AND review_status='PROPOSED'
            RETURNING review_version""",(user_id,instance_id,reflection_id,expected_version))
        updated=cur.fetchone()
        if updated is None or updated["review_version"]!=expected_version+1:
            raise VersionConflict("reflection rejection lost review fence")
    return {"previous_version":expected_version,"final_version":expected_version+1,
            "historical_revision":fence.revision,"next_expiry":fence.next_expiry,
            "outcome":"EVIDENCE_REJECTED","owner_event_id":None}
