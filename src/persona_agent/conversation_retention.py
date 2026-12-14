"""Conversation/Memory-owned monotonic evidence exclusion.

The existing immutable owner-remediation receipt is the authoritative
exclusion marker. Its insertion (not a synthetic delivery/owner revision
or a deletion) commits the effect. All historical content is retained.
"""
from .memory_read_policy import capture_historical_read_fence,require_historical_read_fence
from .runtime import PermissionDenied,VersionConflict

EXCLUSION_TARGETS={
    "response":("conversation_responses","response_id"),
    "summary":("conversation_summaries","summary_id"),
    "episode":("memory_episodes","episode_id"),
    "thread":("dialogue_threads","thread_id"),
    "referent":("dialogue_referents","referent_id"),
    "pending_act":("dialogue_pending_acts","act_id"),
    "tool_call":("conversation_tool_calls","tool_call_id"),
    "followup":("conversation_assistant_followups","tool_call_id"),
}
EXCLUSION_OUTCOMES={"response":"RESPONSE_EXCLUDED","summary":"SUMMARY_EXCLUDED","episode":"EPISODE_EXCLUDED",
    "thread":"THREAD_EXCLUDED","referent":"REFERENT_EXCLUDED","pending_act":"PENDING_ACT_EXCLUDED",
    "tool_call":"TOOL_CALL_EXCLUDED","followup":"FOLLOWUP_EXCLUDED"}


def exclusion_surface(change,review):
    """Choose one exact reviewed identity; reject cross-surface ambiguity."""
    allowed={"CONVERSATION":("response","summary","thread","referent","pending_act","tool_call","followup"),
             "MEMORY":("episode",)}.get(change.owner,())
    if review.owner!=change.owner:
        raise PermissionDenied("exact evidence exclusion owner review required")
    surfaces=[d.identity.surface for d in review.decisions
              if d.identity.object_id==change.object_id and d.identity.surface in allowed
              and d.disposition=="EXCLUDE_FROM_RECALL_REQUIRED"]
    if len(surfaces)!=1:
        raise PermissionDenied("one exact evidence exclusion decision required")
    return surfaces[0]


def exclusion_plan(cur,auth,change,review,*,apply=False):
    """Independently prove withdrawn lineage; the review alone is insufficient."""
    surface=exclusion_surface(change,review)
    uid,iid=auth.user_id,auth.instance_id
    fence=capture_historical_read_fence(cur,uid,iid)
    cur.execute("""SELECT conversation_evidence_withdrawn_dependency(%s,%s,%s,%s,%s) AS linked,
                          conversation_retention_excluded(%s,%s,%s,%s) AS excluded""",
        (uid,iid,change.object_id,review.target.memory_id,surface,
         uid,iid,change.object_id,surface))
    row=cur.fetchone()
    if not row["linked"] or row["excluded"] or change.expected_version!=0:
        raise VersionConflict("evidence exclusion requires an unexcluded exact withdrawn dependency")
    if apply:
        # Coordinator holds the exact owner row and exclusive historical
        # fence. Its checked receipt insertion is the only owner mutation.
        require_historical_read_fence(cur,uid,iid,fence)
    return {"previous_version":0,"final_version":1,
            "historical_revision":fence.revision,"next_expiry":fence.next_expiry,
            "outcome":EXCLUSION_OUTCOMES[surface],"owner_event_id":None}
