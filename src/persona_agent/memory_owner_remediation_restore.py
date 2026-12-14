"""Governance v5 pins narrow remediation receipts and late-write schema."""
import hmac
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .operation_contracts import require_idle
from .retention_governance import _begin,_scope_args,FLAGS
from .memory_restore_contracts import metadata_digest
from .memory_cross_owner_restore import _checkpoint_cross_owner
from .memory_owner_remediation import _RECEIPTS,_receipt
from .runtime import PermissionDenied,VersionConflict

TABLE="memory_owner_remediation_receipts"
_LATE_TRIGGERS=(
    ("conversation_responses","zz_withdrawn_owner_conversation_responses","RESPONSE","INSERT"),
    ("conversation_assistant_followups","zz_withdrawn_owner_conversation_assistant_followups","FOLLOWUP","INSERT"),
    ("conversation_tool_results","zz_withdrawn_owner_conversation_tool_results","TOOL_RESULT","INSERT"),
    ("procedure_agent_operation_results","zz_withdrawn_owner_procedure_agent_operation_results","AGENT_RESULT","INSERT"),
    ("dialogue_referents","zz_withdrawn_owner_dialogue_referents","DIRECT","INSERT"),
    ("conversation_response_raw_lineage","zz_withdrawn_owner_conversation_response_raw_lineage","RAW_RESPONSE","INSERT"),
    ("conversation_summaries","zz_withdrawn_owner_conversation_summaries","SUMMARY","INSERT"),
    ("memory_episodes","zz_withdrawn_owner_memory_episodes","EPISODE","INSERT"),
    ("cognitive_jobs","zz_withdrawn_owner_cognitive_jobs","COGNITIVE_JOB","INSERT OR UPDATE"),
    ("cognitive_reflections","zz_withdrawn_owner_cognitive_reflections","REFLECTION","INSERT"),
    ("cognitive_intentions","zz_withdrawn_owner_cognitive_intentions","INTENTION","INSERT"),
    ("cognitive_expectation_revisions","zz_withdrawn_owner_cognitive_expectation_revisions","ARRAY","INSERT"),
    ("cognitive_predictions","zz_withdrawn_owner_cognitive_predictions","PREDICTION","INSERT"),
    ("cognitive_expectation_comparisons","zz_withdrawn_owner_cognitive_expectation_comparisons","COMPARISON","INSERT"),
    ("cognitive_prediction_resolutions","zz_withdrawn_owner_cognitive_prediction_resolutions","PREDICTION_RESOLUTION","INSERT"),
    ("emotion_appraisals","zz_withdrawn_owner_emotion_appraisals","DIRECT","INSERT"),
    ("relationship_observations","zz_withdrawn_owner_relationship_observations","RELATIONSHIP","INSERT"),
    ("relationship_preference_revisions","zz_withdrawn_owner_relationship_preference_revisions","DIRECT","INSERT"),
    ("goal_records","zz_withdrawn_owner_goal_records","DIRECT","INSERT"),
    ("goal_evidence","zz_withdrawn_owner_goal_evidence","DIRECT","INSERT"),
    ("goal_strategies","zz_withdrawn_owner_goal_strategies","DIRECT","INSERT"),
    ("goal_strategy_selections","zz_withdrawn_owner_goal_strategy_selections","DIRECT","INSERT"),
    ("goal_tasks","zz_withdrawn_owner_goal_tasks","APPROVAL","INSERT"),
    ("task_outcome_reports","zz_withdrawn_owner_task_outcome_reports","APPROVAL","INSERT"),
    ("task_user_confirmations","zz_withdrawn_owner_task_user_confirmations","APPROVAL","INSERT"),
    ("task_priority_rules","zz_withdrawn_owner_task_priority_rules","APPROVAL","INSERT"),
    ("goal_outcome_assessments","zz_withdrawn_owner_goal_outcome_assessments","APPROVAL","INSERT"),
    ("personalized_procedure_revisions","zz_withdrawn_owner_personalized_procedure_revisions","APPROVAL","INSERT"),
    ("procedure_template_versions","zz_withdrawn_owner_procedure_template_versions","PUBLISHER","INSERT"),
    ("procedure_runs","zz_withdrawn_owner_procedure_runs","APPROVAL","INSERT"),
    ("procedure_run_step_events","zz_withdrawn_owner_procedure_run_step_events","APPROVAL","INSERT"),
    ("procedure_agent_operation_authorizations","zz_withdrawn_owner_procedure_agent_operation_authorizations","APPROVAL","INSERT"),
    ("procedure_run_evaluations","zz_withdrawn_owner_procedure_run_evaluations","DIRECT","INSERT"),
    ("procedure_adaptation_proposals","zz_withdrawn_owner_procedure_adaptation_proposals","DIRECT","INSERT"),
    ("procedure_adaptation_decisions","zz_withdrawn_owner_procedure_adaptation_decisions","APPROVAL","INSERT"),
)
_FUNCTIONS=("require_unwithdrawn_owner_sources(uuid,uuid,uuid[])",
    "owner_summary_source_ids(uuid,uuid,uuid,bigint,bigint,uuid[])",
    "owner_job_source_ids(uuid,uuid,uuid)","fence_withdrawn_owner_evidence()",
    "fence_owner_remediation_receipt()",
    "cognitive_reflection_ancestry(uuid,uuid,uuid)",
    "cognitive_reflection_withdrawn_dependency(uuid,uuid,uuid,uuid)",
    "protect_cognitive_reflection_parent()",
    "fence_transitive_cognitive_evidence()",
    "conversation_retention_excluded(uuid,uuid,uuid,text)",
    "conversation_summary_withdrawn_dependency(uuid,uuid,uuid,uuid)",
    "conversation_evidence_withdrawn_dependency(uuid,uuid,uuid,uuid,text)",
    "response_raw_lineage_current(uuid,uuid,uuid)",
    "response_lineage_derived_text(uuid,uuid,uuid,boolean,text)",
    "fence_conversation_retention_derivation()",
    "conversation_exclusion_surface(text)",
    "conversation_withdrawn_turns(uuid,uuid,uuid,uuid[])",
    "conversation_response_withdrawn_dependency(uuid,uuid,uuid,uuid)",
    "dialogue_tool_withdrawn_dependency(uuid,uuid,uuid,uuid,text)",
    "dialogue_tool_exclusion_conversation(uuid,uuid,uuid,text)",
    "fence_dialogue_tool_retention()",
    "workflow_exclusion_surface(text)",
    "workflow_retention_excluded(uuid,uuid,uuid,text)",
    "workflow_retention_parents(uuid,uuid,uuid,text)",
    "workflow_retention_direct_withdrawn(uuid,uuid,uuid,uuid,text)",
    "workflow_retention_dependency(uuid,uuid,uuid,uuid,text)",
    "fence_workflow_retention()",
    "goal_evidence_current(uuid,uuid,uuid,uuid[])",
    "goal_report_reference_current(uuid,uuid,uuid,uuid)",
    "workflow_task_report_current(uuid,uuid,uuid)",
    "workflow_task_confirmation_current(uuid,uuid,uuid)",
    "workflow_step_event_current(uuid,uuid,uuid)",
    "workflow_evaluation_current(uuid,uuid,uuid)",
    "workflow_proposal_current(uuid,uuid,uuid)",
    "workflow_completion_surface(uuid,uuid,uuid)",
    "workflow_agent_grant_current(uuid,uuid,uuid)",
    "workflow_agent_task_completion_current(uuid,uuid,uuid)",
    "research_task_completion_binding_current(uuid,uuid,uuid)",
    "external_research_result_current(uuid,uuid,uuid,bigint)",
    "research_synthesis_input_current(uuid,uuid,uuid)",
    "workflow_variant_current(uuid,uuid,uuid,integer)",
    "workflow_template_publications(uuid,integer)",
    "workflow_template_version_current(uuid,integer)",
    "workflow_shared_template_current(uuid,integer)",
    "lock_shared_template_evidence(uuid,integer)",
    "lock_shared_run_evidence(uuid,uuid,uuid)",
    "workflow_run_base_current(uuid,uuid,uuid)",
    "workflow_runtime_branch_state(uuid,uuid,uuid)",
    "goal_proposal_evidence_current(uuid,uuid,uuid)",
    "research_selection_review_current(uuid,uuid,uuid)",
    "fence_shared_template_use()",
    "bump_historical_recall_revision()")


def remediation_schema_evidence(cur):
    cur.execute("""SELECT conname,contype::text AS kind,convalidated,
        pg_get_constraintdef(oid) AS definition FROM pg_constraint
        WHERE conrelid=to_regclass(%s) AND contype IN ('c','f','p','u')
        ORDER BY conname LIMIT 65""",(TABLE,))
    constraints=cur.fetchall()
    if (len(constraints)>64 or not any(c["definition"]=="PRIMARY KEY (user_id, instance_id, request_id)" for c in constraints)
            or not any(c["definition"]=="UNIQUE (user_id, instance_id, review_id)" for c in constraints)
            or not {"remediation_owner_v5","remediation_outcome_v7","remediation_owner_shape_v7"}.issubset(
                {c["conname"] for c in constraints if c["kind"]=="c"})
            or sum(c["kind"]=="f" for c in constraints)!=3
            or any(c["convalidated"] is not True or c["definition"] is None for c in constraints)):
        raise VersionConflict("owner remediation constraints inconsistent")
    expected={name:(table,"fence_withdrawn_owner_evidence",True,shape,op)
              for table,name,shape,op in _LATE_TRIGGERS}
    expected["immutable_memory_owner_remediation"]=(TABLE,"protect_private_admin_evidence",False,None,None)
    expected["exact_memory_owner_remediation"]=(TABLE,"fence_owner_remediation_receipt",False,None,None)
    expected["zz_transitive_cognitive_reflection"]=("cognitive_reflections","fence_transitive_cognitive_evidence",True,None,"INSERT OR UPDATE")
    expected["zz_transitive_cognitive_intention"]=("cognitive_intentions","fence_transitive_cognitive_evidence",True,None,"INSERT")
    expected["protect_cognitive_reflection_parent"]=("cognitive_reflections","protect_cognitive_reflection_parent",False,None,None)
    expected["historical_recall_owner_exclusion"]=(TABLE,"bump_historical_recall_revision",True,None,"INSERT")
    expected["zz_retention_summary_derivation"]=("conversation_summaries","fence_conversation_retention_derivation",True,None,"INSERT")
    expected["zz_retention_episode_derivation"]=("memory_episodes","fence_conversation_retention_derivation",True,None,"INSERT")
    expected["zz_dialogue_retention_dialogue_threads"]=("dialogue_threads","fence_dialogue_tool_retention",True,None,"INSERT OR UPDATE")
    expected["zz_dialogue_retention_dialogue_turn_links"]=("dialogue_turn_links","fence_dialogue_tool_retention",True,None,"INSERT")
    expected["zz_dialogue_retention_dialogue_referents"]=("dialogue_referents","fence_dialogue_tool_retention",True,None,"INSERT")
    expected["zz_dialogue_retention_dialogue_pending_acts"]=("dialogue_pending_acts","fence_dialogue_tool_retention",True,None,"INSERT OR UPDATE")
    expected["zz_dialogue_retention_conversation_tool_calls"]=("conversation_tool_calls","fence_dialogue_tool_retention",True,None,"INSERT OR UPDATE")
    expected["zz_dialogue_retention_conversation_tool_results"]=("conversation_tool_results","fence_dialogue_tool_retention",True,None,"INSERT")
    expected["zz_dialogue_retention_conversation_assistant_followups"]=("conversation_assistant_followups","fence_dialogue_tool_retention",True,None,"INSERT")
    expected["zz_workflow_retention_goal_evidence"]=("goal_evidence","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_goal_assessment"]=("goal_outcome_assessments","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_task_outcome"]=("task_outcome_reports","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_task_confirmation"]=("task_user_confirmations","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_run_step_event"]=("procedure_run_step_events","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_procedure_evaluation"]=("procedure_run_evaluations","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_procedure_proposal"]=("procedure_adaptation_proposals","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_goal_assessment_pin"]=("goal_outcome_report_pins","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_evaluation_pin"]=("procedure_evaluation_step_evidence","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_research_authorization"]=("external_strategy_research","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_synthesis_authorization"]=("research_synthesis_jobs","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_task_agent_completion"]=("task_agent_completions","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_task_research_completion"]=("task_research_completions","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_agent_authorization"]=("procedure_agent_operation_authorizations","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_adaptation_decision"]=("procedure_adaptation_decisions","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_completion_pin"]=("task_confirmation_prerequisites","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_resume_link"]=("procedure_agent_resume_links","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_agent_result"]=("procedure_agent_operation_results","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_research_task_grant"]=("goal_research_task_grants","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_research_result"]=("external_strategy_research_results","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_synthesis_result"]=("research_synthesis_results","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_research_strategy_pin"]=("goal_strategy_external_sources","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_synthesis_strategy_pin"]=("goal_strategy_synthesis_links","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_strategy_effectiveness"]=("goal_strategy_effectiveness_reviews","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_goal_learning"]=("goal_learning_reviews","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_goal_contribution"]=("goal_contribution_reviews","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_goal_plan"]=("goal_plan_reviews","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_research_suitability"]=("goal_research_suitability_reviews","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_procedure_contribution"]=("procedure_contribution_reviews","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_runtime_branch"]=("procedure_runtime_branch_decisions","fence_workflow_retention",True,None,"INSERT")
    expected["zz_workflow_retention_template_publication"]=("procedure_template_versions","fence_workflow_retention",True,None,"INSERT")
    expected["zz_shared_template_use_publication"]=("procedure_template_versions","fence_shared_template_use",True,None,"INSERT")
    expected["zz_shared_template_use_variant_revision"]=("personalized_procedure_revisions","fence_shared_template_use",True,None,"INSERT")
    expected["zz_shared_template_use_run"]=("procedure_runs","fence_shared_template_use",True,None,"INSERT")
    expected["zz_shared_template_use_agent_authorization"]=("procedure_agent_operation_authorizations","fence_shared_template_use",True,None,"INSERT")
    expected["zz_shared_template_use_agent_result"]=("procedure_agent_operation_results","fence_shared_template_use",True,None,"INSERT")
    expected["zz_shared_template_use_step_event"]=("procedure_run_step_events","fence_shared_template_use",True,None,"INSERT")
    expected["zz_shared_template_use_evaluation"]=("procedure_run_evaluations","fence_shared_template_use",True,None,"INSERT")
    expected["zz_shared_template_use_branch"]=("procedure_runtime_branch_decisions","fence_shared_template_use",True,None,"INSERT")
    cur.execute("""SELECT t.tgname,t.tgenabled::text AS enabled,t.tgdeferrable,t.tginitdeferred,
        p.proname,c.relname,pg_get_triggerdef(t.oid) AS definition,
        pg_get_functiondef(p.oid) AS function_definition
        FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_class c ON c.oid=t.tgrelid
        WHERE NOT t.tgisinternal AND t.tgname=ANY(%s::text[])
          AND c.oid=to_regclass(c.relname) ORDER BY t.tgname""",(list(expected),))
    rows=cur.fetchall()
    if len(rows)!=len(expected) or {r["tgname"] for r in rows}!=set(expected):
        raise VersionConflict("owner remediation trigger inventory inconsistent")
    for row in rows:
        table,fn,deferred,shape,op=expected[row["tgname"]]
        if (row["relname"]!=table or row["proname"]!=fn or row["enabled"] not in ("O","A")
                or row["tgdeferrable"] is not deferred or row["tginitdeferred"] is not deferred
                or row["definition"] is None or row["function_definition"] is None):
            raise VersionConflict("owner remediation trigger boundary inconsistent")
        if deferred and (f"AFTER {op} ON " not in row["definition"]
                or (shape is not None and f"fence_withdrawn_owner_evidence('{shape}')" not in row["definition"])
                or (shape is None and f"{fn}()" not in row["definition"])):
            raise VersionConflict("owner remediation trigger shape inconsistent")
        if row["tgname"]=="historical_recall_owner_exclusion" and any(
                owner not in row["definition"] for owner in ("CONVERSATION","MEMORY","GOAL","TASK","PROCEDURE")):
            raise VersionConflict("owner exclusion historical revision fence inconsistent")
        if row["tgname"]=="protect_cognitive_reflection_parent" and "BEFORE UPDATE ON " not in row["definition"]:
            raise VersionConflict("reflection ancestry protection inconsistent")
    cur.execute("""SELECT i.indisunique,i.indisvalid,i.indisready,
        pg_get_indexdef(i.indexrelid) AS definition,pg_get_expr(i.indpred,i.indrelid) AS predicate
        FROM pg_index i WHERE i.indexrelid=to_regclass('remediation_exclusion_once_idx')
        AND i.indrelid=to_regclass(%s)""",(TABLE,))
    index=cur.fetchone()
    if (index is None or not all(index[k] is True for k in ("indisunique","indisvalid","indisready"))
            or "(user_id, instance_id, object_id, outcome)" not in index["definition"]
            or index["predicate"] is None or "CONVERSATION" not in index["predicate"]
            or any(owner not in index["predicate"] for owner in ("MEMORY","GOAL","TASK","PROCEDURE"))):
        raise VersionConflict("owner exclusion identity index inconsistent")
    cur.execute("""SELECT name,pg_get_functiondef(to_regprocedure(name)) AS definition
        FROM unnest(%s::text[]) AS names(name) ORDER BY name""",(list(_FUNCTIONS),))
    functions=cur.fetchall()
    if len(functions)!=len(_FUNCTIONS) or any(r["definition"] is None for r in functions):
        raise VersionConflict("owner remediation fence functions unavailable")
    view_names=("current_dialogue_threads","current_dialogue_referents","current_dialogue_acts","current_conversation_followups")
    cur.execute("""SELECT name,pg_get_viewdef(to_regclass(name),true) AS definition
        FROM unnest(%s::text[]) AS names(name) ORDER BY name""",(list(view_names),))
    views=cur.fetchall()
    if (len(views)!=len(view_names) or any(r["definition"] is None
            or "conversation_retention_excluded" not in r["definition"] for r in views)):
        raise VersionConflict("dialogue/tool exclusion views unavailable")
    return {"exclusion_index_sha256":metadata_digest(index["definition"]),
        "dialogue_tool_views":[{"name":r["name"],"definition_sha256":metadata_digest(r["definition"])} for r in views],
        "constraints":[{"name":r["conname"],"kind":r["kind"],
        "definition_sha256":metadata_digest(r["definition"])} for r in constraints],
        "triggers":[{"name":r["tgname"],"enabled":r["enabled"],
        "definition_sha256":metadata_digest(r["definition"]),
        "function_sha256":metadata_digest(r["function_definition"])} for r in rows],
        "functions":[{"name":r["name"],"definition_sha256":metadata_digest(r["definition"])} for r in functions]}


def _checkpoint_remediation(cur,auth):
    deadline=monotonic()+5
    def bounded():
        if monotonic()>deadline:
            raise VersionConflict("owner remediation checkpoint time bound reached")
    prior=_checkpoint_cross_owner(cur,auth)
    bounded()
    schema=remediation_schema_evidence(cur)
    cur.execute(_RECEIPTS+""" WHERE r.user_id=%s AND r.instance_id=%s
        ORDER BY r.request_id LIMIT 257""",_scope_args(auth))
    rows=cur.fetchall()
    if len(rows)>256:
        raise VersionConflict("owner remediation checkpoint bound reached")
    evidence=[]
    for row in rows:
        bounded()
        evidence.append(_receipt(cur,row,replayed=False))
    bounded()
    checkpoint={"contract_version":5,"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "governance_v4_sha256":prior["checkpoint_sha256"],"owner_remediation_count":len(rows),
        "owner_remediation_sha256":metadata_digest(evidence),"remediation_schema_sha256":metadata_digest(schema)}
    return {**checkpoint,"checkpoint_sha256":metadata_digest({"domain":"memory.governance.restore.v5",
        "checkpoint":checkpoint})}


def capture_remediation_checkpoint(connection,auth,*,expected_sha256=None):
    require_idle(connection)
    _authority(auth)
    if expected_sha256 is not None and (type(expected_sha256) is not str or len(expected_sha256)!=64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise PermissionDenied("independently retained scoped governance v5 digest required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            result={"type":"memory_governance_v5_checkpoint",**_checkpoint_remediation(cur,auth),
                    "startup_authorized":False,"restoration_complete":False,
                    "dependency_closure_complete":False,**FLAGS}
            if expected_sha256 is not None:
                result.update(type="memory_governance_v5_verification",
                    checkpoint_matches=hmac.compare_digest(result["checkpoint_sha256"],expected_sha256))
            return result
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("owner remediation checkpoint unavailable; reload") from exc
