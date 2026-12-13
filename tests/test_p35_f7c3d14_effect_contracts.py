"""Reserved staged effects never claim an independently committed erasure."""
from uuid import uuid4
import pytest
from pydantic import ValidationError
from persona_agent.memory_owner_effect_contracts import MemoryOwnerEffectsReceipt
from persona_agent.memory_disposition_bundle_contracts import DispositionBundleRequest
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest,DirectMemoryRemovalCounts


def fields():
    bundle=DispositionBundleRequest(request_id=uuid4(),target=MemoryRemovalPlanRequest(
        memory_id=uuid4(),erasure_request_id=uuid4(),requested_version=2,
        preparation_request_id=uuid4(),expected_review_revision=1,expected_historical_revision=7),
        expected_governance_revision=1,review_ids=[uuid4(),uuid4()])
    counts=DirectMemoryRemovalCounts(memory_records=1,memory_revisions=2,
        memory_meaning_associations=2,memory_meaning_components=1,memory_claim_support=1,
        memory_extraction_candidates=1,memory_model_candidates=1,memory_entity_evidence_links=1)
    return dict(user_id=uuid4(),instance_id=uuid4(),principal_id=uuid4(),bundle=bundle,
        manifest_sha256="0"*64,bundle_approval_sha256="1"*64,affected_counts=counts,
        disposition_count=2,previous_historical_revision=7,final_historical_revision=13,
        postcondition_sha256="2"*64,event_id=uuid4())


def test_effect_receipt_accepts_actual_multirow_fence_and_exact_bundle():
    data=fields()
    receipt=MemoryOwnerEffectsReceipt(**data)
    assert receipt.final_historical_revision==13
    assert MemoryOwnerEffectsReceipt.model_validate_json(receipt.model_dump_json())==receipt
    assert not receipt.logical_owner_removal_committed and not receipt.transaction_commit_authorized
    for extra in ({"final_historical_revision":7},{"previous_historical_revision":6},
                  {"disposition_count":1},{"disposition_count":True},
                  {"affected_counts":data["affected_counts"].model_copy(update={"memory_revisions":1})},
                  {"contract_version":1},{"contract_version":True},{"postcondition_sha256":"bad"}):
        with pytest.raises(ValidationError):
            MemoryOwnerEffectsReceipt(**{**data,**extra})


def test_effect_receipt_rejects_completion_or_execution_claims():
    data=fields()
    for flag in ("logical_owner_removal_committed","transaction_commit_authorized",
                 "erasure_confirmed","propagation_complete","physical_erasure_confirmed"):
        for bad in (True,0,"false"):
            with pytest.raises(ValidationError):
                MemoryOwnerEffectsReceipt(**{**data,flag:bad})
    with pytest.raises(ValidationError):
        MemoryOwnerEffectsReceipt(**data,execution_authorized=True)
