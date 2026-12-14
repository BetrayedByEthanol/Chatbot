"""Owner-scoped monotonic evidence exclusion.

The existing immutable owner-remediation receipt is the authoritative
exclusion marker. Its insertion (not a synthetic delivery/owner revision
or a deletion) commits the effect. All historical content is retained.
"""
from .memory_read_policy import capture_historical_read_fence,require_historical_read_fence
from .runtime import PermissionDenied,VersionConflict
from .memory_cross_owner_contracts import WORKFLOW_EXCLUSION_SURFACES

EXCLUSION_TARGETS={
    "response":("conversation_responses","response_id"),
    "summary":("conversation_summaries","summary_id"),
    "episode":("memory_episodes","episode_id"),
    "thread":("dialogue_threads","thread_id"),
    "referent":("dialogue_referents","referent_id"),
    "pending_act":("dialogue_pending_acts","act_id"),
    "tool_call":("conversation_tool_calls","tool_call_id"),
    "followup":("conversation_assistant_followups","tool_call_id"),
    "goal_evidence":("goal_evidence","evidence_id"),
    "goal_assessment":("goal_outcome_assessments","assessment_id"),
    "task_outcome":("task_outcome_reports","report_id"),
    "task_confirmation":("task_user_confirmations","confirmation_id"),
    "run_step_event":("procedure_run_step_events","step_event_id"),
    "procedure_evaluation":("procedure_run_evaluations","evaluation_id"),
    "procedure_proposal":("procedure_adaptation_proposals","proposal_id"),
    "research_authorization":("external_strategy_research","research_id"),
    "synthesis_authorization":("research_synthesis_jobs","synthesis_id"),
    "task_agent_completion":("task_agent_completions","completion_id"),
    "task_research_completion":("task_research_completions","completion_id"),
    "agent_authorization":("procedure_agent_operation_authorizations","operation_id"),
    "adaptation_decision":("procedure_adaptation_decisions","proposal_id"),
    "strategy_effectiveness":("goal_strategy_effectiveness_reviews","review_id"),
    "goal_learning":("goal_learning_reviews","learning_id"),
    "goal_contribution":("goal_contribution_reviews","review_id"),
    "goal_plan":("goal_plan_reviews","review_id"),
    "research_suitability":("goal_research_suitability_reviews","review_id"),
    "procedure_contribution":("procedure_contribution_reviews","review_id"),
    "runtime_branch":("procedure_runtime_branch_decisions","decision_id"),
    "template_publication":("procedure_template_versions","published_event_id"),
}
EXCLUSION_SCOPE_COLUMNS={"template_publication":("source_user_id","source_instance_id")}
EXCLUSION_OUTCOMES={"response":"RESPONSE_EXCLUDED","summary":"SUMMARY_EXCLUDED","episode":"EPISODE_EXCLUDED",
    "thread":"THREAD_EXCLUDED","referent":"REFERENT_EXCLUDED","pending_act":"PENDING_ACT_EXCLUDED",
    "tool_call":"TOOL_CALL_EXCLUDED","followup":"FOLLOWUP_EXCLUDED",
    "goal_evidence":"GOAL_EVIDENCE_EXCLUDED",
    "goal_assessment":"GOAL_ASSESSMENT_EXCLUDED",
    "task_outcome":"TASK_OUTCOME_EXCLUDED",
    "task_confirmation":"TASK_CONFIRMATION_EXCLUDED",
    "run_step_event":"STEP_EVENT_EXCLUDED",
    "procedure_evaluation":"PROCEDURE_EVALUATION_EXCLUDED",
    "procedure_proposal":"PROCEDURE_PROPOSAL_EXCLUDED",
    "research_authorization":"RESEARCH_AUTHORIZATION_EXCLUDED",
    "synthesis_authorization":"SYNTHESIS_AUTHORIZATION_EXCLUDED",
    "task_agent_completion":"AGENT_COMPLETION_EXCLUDED",
    "task_research_completion":"RESEARCH_COMPLETION_EXCLUDED",
    "agent_authorization":"AGENT_AUTHORIZATION_EXCLUDED",
    "adaptation_decision":"ADAPTATION_DECISION_EXCLUDED",
    "strategy_effectiveness":"STRATEGY_EFFECTIVENESS_EXCLUDED",
    "goal_learning":"GOAL_LEARNING_EXCLUDED",
    "goal_contribution":"GOAL_CONTRIBUTION_EXCLUDED",
    "goal_plan":"GOAL_PLAN_EXCLUDED",
    "research_suitability":"RESEARCH_SUITABILITY_EXCLUDED",
    "procedure_contribution":"PROCEDURE_CONTRIBUTION_EXCLUDED",
    "runtime_branch":"RUNTIME_BRANCH_EXCLUDED",
    "template_publication":"TEMPLATE_PUBLICATION_EXCLUDED",
}
EXCLUSION_OWNERS={"CONVERSATION":("response","summary","thread","referent","pending_act","tool_call","followup"),
    "MEMORY":("episode",),**WORKFLOW_EXCLUSION_SURFACES}


def exclusion_surface(change,review):
    """Choose one exact reviewed identity; reject cross-surface ambiguity."""
    allowed=EXCLUSION_OWNERS.get(change.owner,())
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
    if surface=="template_publication":
        cur.execute("""SELECT count(*) AS n FROM procedure_template_versions
                       WHERE source_user_id=%s AND source_instance_id=%s AND published_event_id=%s""",
                    (uid,iid,change.object_id))
        if cur.fetchone()["n"]!=1:
            raise VersionConflict("exact shared publication identity unavailable")
    fence=capture_historical_read_fence(cur,uid,iid)
    if change.owner in WORKFLOW_EXCLUSION_SURFACES:
        dependency,marker="workflow_retention_dependency","workflow_retention_excluded"
    else:
        dependency,marker="conversation_evidence_withdrawn_dependency","conversation_retention_excluded"
    cur.execute(f"""SELECT {dependency}(%s,%s,%s,%s,%s) AS linked,
                          {marker}(%s,%s,%s,%s) AS excluded""",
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
