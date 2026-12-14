"""Cross-owner disposition attestations, not owner execution authorizations."""
from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import Field,field_validator,model_validator
from .model_registry_contracts import Contract
from .memory_removal_contracts import MemoryRemovalPlanRequest
from .memory_restore_contracts import Digest

Owner=Literal["MEMORY","CONVERSATION","COGNITION","EMOTION","RELATIONSHIP","GOAL",
              "TASK","PROCEDURE","RUNTIME","EXTERNAL"]
OWNERS=("MEMORY","CONVERSATION","COGNITION","EMOTION","RELATIONSHIP","GOAL",
        "TASK","PROCEDURE","RUNTIME","EXTERNAL")
# Fixed surface vocabulary; never interpreted as caller-provided SQL.
OWNER_SURFACES={
    "MEMORY":("shared_memory","same_slot_explicit_candidate","same_slot_model_candidate",
        "explicit_report","meaning_notice","episode","pattern","pattern_evidence","entity_link",
        "entity_revision","entity_relationship_revision","experience_marker","recall_observation","retrieval_feedback"),
    "CONVERSATION":("source_turn","response","raw_lineage","summary","summary_job","followup",
        "tool_call","thread","referent","pending_act","delivery_offer"),
    "COGNITION":("cognitive_job","reflection","intention","prediction","prediction_resolution","expectation_comparison"),
    "EMOTION":("appraisal","emotion_state"),
    "RELATIONSHIP":("relationship_observation","relationship_preference_revision","relationship_state"),
    "GOAL":("goal","goal_evidence","goal_assessment","strategy","strategy_selection","goal_status_revision",
            "research_authorization","synthesis_authorization",
            "strategy_effectiveness","goal_learning","goal_contribution","goal_plan","research_suitability"),
    "TASK":("task","task_dependency","task_outcome","task_confirmation","task_priority",
            "task_agent_completion","task_research_completion"),
    "PROCEDURE":("variant","variant_revision","template_version","run","run_step_event","agent_authorization",
                 "procedure_evaluation","procedure_proposal","adaptation_decision",
                 "procedure_contribution","runtime_branch","template_publication"),
    "RUNTIME":("journal_event","delivery","outbox","receipt","operation","diagnostic","model_dispatch"),
    "EXTERNAL":("provider_store","external_index_cache","export_copy","backup_replica_wal",
        "process_buffer","restore_replay"),
}
SURFACE_OWNER={surface:owner for owner,surfaces in OWNER_SURFACES.items() for surface in surfaces}
WORKFLOW_EXCLUSION_SURFACES={
    "GOAL":("goal_evidence","goal_assessment","research_authorization","synthesis_authorization",
            "strategy_effectiveness","goal_learning","goal_contribution","goal_plan","research_suitability"),
    "TASK":("task_outcome","task_confirmation","task_agent_completion","task_research_completion"),
    "PROCEDURE":("run_step_event","procedure_evaluation","procedure_proposal","agent_authorization","adaptation_decision",
                 "procedure_contribution","runtime_branch","template_publication"),
}
LIMIT=256
Disposition=Literal["PRESERVE_WITH_REVIEW","RECONCILE_SHARED_EVIDENCE","EXCLUDE_FROM_RECALL_REQUIRED",
    "REAPPRAISE_OR_REBUILD_REQUIRED","OWNER_REMOVE_OR_REDACT_REQUIRED",
    "CANCEL_OR_REVALIDATE_REQUIRED","EXTERNAL_COPY_RECONCILIATION_REQUIRED","EXTERNAL_NO_COPY_ATTESTED"]
_ALLOWED={
    "MEMORY":("PRESERVE_WITH_REVIEW","RECONCILE_SHARED_EVIDENCE","EXCLUDE_FROM_RECALL_REQUIRED",
              "REAPPRAISE_OR_REBUILD_REQUIRED","OWNER_REMOVE_OR_REDACT_REQUIRED"),
    "CONVERSATION":("PRESERVE_WITH_REVIEW","RECONCILE_SHARED_EVIDENCE","EXCLUDE_FROM_RECALL_REQUIRED",
                    "OWNER_REMOVE_OR_REDACT_REQUIRED","CANCEL_OR_REVALIDATE_REQUIRED"),
    "COGNITION":("PRESERVE_WITH_REVIEW","REAPPRAISE_OR_REBUILD_REQUIRED","OWNER_REMOVE_OR_REDACT_REQUIRED",
                 "CANCEL_OR_REVALIDATE_REQUIRED"),
    "EMOTION":("PRESERVE_WITH_REVIEW","REAPPRAISE_OR_REBUILD_REQUIRED","OWNER_REMOVE_OR_REDACT_REQUIRED"),
    "RELATIONSHIP":("PRESERVE_WITH_REVIEW","REAPPRAISE_OR_REBUILD_REQUIRED","RECONCILE_SHARED_EVIDENCE",
                    "OWNER_REMOVE_OR_REDACT_REQUIRED"),
    "GOAL":("PRESERVE_WITH_REVIEW","RECONCILE_SHARED_EVIDENCE","EXCLUDE_FROM_RECALL_REQUIRED","REAPPRAISE_OR_REBUILD_REQUIRED",
            "CANCEL_OR_REVALIDATE_REQUIRED"),
    "TASK":("PRESERVE_WITH_REVIEW","RECONCILE_SHARED_EVIDENCE","EXCLUDE_FROM_RECALL_REQUIRED","CANCEL_OR_REVALIDATE_REQUIRED"),
    "PROCEDURE":("PRESERVE_WITH_REVIEW","RECONCILE_SHARED_EVIDENCE","EXCLUDE_FROM_RECALL_REQUIRED","CANCEL_OR_REVALIDATE_REQUIRED",
                 "OWNER_REMOVE_OR_REDACT_REQUIRED"),
    "RUNTIME":("PRESERVE_WITH_REVIEW","OWNER_REMOVE_OR_REDACT_REQUIRED","CANCEL_OR_REVALIDATE_REQUIRED"),
    "EXTERNAL":("EXTERNAL_COPY_RECONCILIATION_REQUIRED","EXTERNAL_NO_COPY_ATTESTED"),
}


class DependencyIdentity(Contract):
    surface:str
    object_id:UUID
    revision:int|None=Field(default=None,strict=True,ge=1,le=2**63-1)
    related_id:UUID|None=None

    @model_validator(mode="after")
    def fixed_identity(self):
        if self.surface not in SURFACE_OWNER:
            raise ValueError("unknown dependency surface")
        if (self.revision is not None)!=(self.surface in ("variant_revision","template_version")):
            raise ValueError("exact version identity required only for versioned surface")
        if (self.related_id is not None)!=(self.surface in ("pattern_evidence","task_dependency","delivery_offer")):
            raise ValueError("exact secondary identity required only for composite surface")
        return self

    def key(self):
        return self.surface,str(self.object_id),self.revision or 0,str(self.related_id or "")


class DependencyDecision(Contract):
    identity:DependencyIdentity
    disposition:Disposition
    evidence_ref:UUID

    @model_validator(mode="after")
    def owner_disposition(self):
        if self.disposition not in _ALLOWED[SURFACE_OWNER[self.identity.surface]]:
            raise ValueError("disposition not supported by this owner review contract")
        owner=SURFACE_OWNER[self.identity.surface]
        if (owner in WORKFLOW_EXCLUSION_SURFACES and self.disposition=="EXCLUDE_FROM_RECALL_REQUIRED"
                and self.identity.surface not in WORKFLOW_EXCLUSION_SURFACES[owner]):
            raise ValueError("only exact workflow evidence supports recall exclusion")
        # Never offer destructive whole-object disposition for aggregate
        # projections or shared approved template versions.
        if self.identity.surface in ("emotion_state","relationship_state") and self.disposition not in (
                "PRESERVE_WITH_REVIEW","REAPPRAISE_OR_REBUILD_REQUIRED"):
            raise ValueError("aggregate state requires preservation or reappraisal")
        if self.identity.surface in ("template_version","template_publication") and self.disposition=="OWNER_REMOVE_OR_REDACT_REQUIRED":
            raise ValueError("shared definition requires separate publisher/consumer reconciliation")
        return self


class CrossOwnerInventoryRequest(Contract):
    target:MemoryRemovalPlanRequest
    expected_governance_revision:int=Field(strict=True,ge=1,le=2**63-2)


class CrossOwnerReview(CrossOwnerInventoryRequest):
    contract_version:Literal[1]=1
    request_id:UUID
    owner:Owner
    expected_inventory_sha256:Digest
    owner_approval_ref:UUID
    dependency_assessment_ref:UUID
    expires_at:datetime
    decisions:tuple[DependencyDecision,...]=Field(max_length=LIMIT)

    @field_validator("contract_version",mode="before")
    @classmethod
    def exact_version(cls,value):
        if type(value) is not int:
            raise ValueError("exact cross-owner contract version required")
        return value

    @field_validator("expires_at",mode="before")
    @classmethod
    def explicit_expiry(cls,value):
        if not isinstance(value,(str,datetime)) or (isinstance(value,str) and not any(c in value for c in ("T","t"," "))):
            raise ValueError("explicit timezone-aware expiry required")
        return value

    @field_validator("expires_at")
    @classmethod
    def timezone_required(cls,value):
        if value.utcoffset() is None:
            raise ValueError("timezone-aware expiry required")
        from datetime import timezone
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def exact_owner(self):
        if self.request_id in (self.target.erasure_request_id,self.target.preparation_request_id):
            raise ValueError("distinct cross-owner request required")
        keys=[d.identity.key() for d in self.decisions]
        if len(set(keys))!=len(keys) or any(SURFACE_OWNER[d.identity.surface]!=self.owner for d in self.decisions):
            raise ValueError("duplicate or foreign owner decision")
        # Canonical ordering without mutating frozen input.
        object.__setattr__(self,"decisions",tuple(sorted(self.decisions,key=lambda d:d.identity.key())))
        return self


class CrossOwnerReconciliation(CrossOwnerInventoryRequest):
    review_ids:tuple[UUID,...]=Field(max_length=len(OWNERS))

    @field_validator("review_ids")
    @classmethod
    def exact_members(cls,value):
        if len(set(value))!=len(value):
            raise ValueError("duplicate cross-owner review")
        return tuple(sorted(value))
