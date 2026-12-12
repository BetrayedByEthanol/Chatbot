"""Pure count, sequence and reserved future outcome contracts."""
from uuid import uuid4

import pytest
from pydantic import ValidationError
from persona_agent.memory_removal_contracts import (
    MemoryRemovalPlanRequest,DirectMemoryRemovalCounts,MemoryOwnerRemovalReceiptContract)


def target():
    return MemoryRemovalPlanRequest(memory_id=uuid4(),erasure_request_id=uuid4(),
        requested_version=2,preparation_request_id=uuid4(),expected_review_revision=1,
        expected_historical_revision=7)


def counts():
    return DirectMemoryRemovalCounts(memory_records=1,memory_revisions=2,
        memory_meaning_associations=3,memory_meaning_components=1,memory_claim_support=2,
        memory_extraction_candidates=1,memory_model_candidates=0,memory_entity_evidence_links=1)


def test_exact_request_and_fixed_removal_sequence():
    request=target()
    assert MemoryRemovalPlanRequest.model_validate_json(request.model_dump_json())==request
    for extra in ({"requested_version":0},{"requested_version":257},{"requested_version":True},
                  {"expected_review_revision":0},{"expected_historical_revision":"7"},
                  {"preparation_request_id":None},{"table":"memory_records"},{"user_id":uuid4()},
                  {"delete":True},{"force":True},{"authorization_ref":uuid4()}):
        with pytest.raises(ValidationError):
            MemoryRemovalPlanRequest(**{**request.model_dump(),**extra})
    c=counts()
    steps=c.sequence()
    assert [s["relation"] for s in steps]==[
        "memory_meaning_associations","memory_meaning_components","memory_claim_support",
        "memory_extraction_candidates","memory_model_candidates","memory_entity_evidence_links",
        "memory_revisions","memory_records"]
    assert [s["expected_rows"] for s in steps]==[3,1,2,1,0,1,2,1]
    assert all(s["disposition"]=="REMOVE_LINKED_ROWS" for s in steps[:6])
    assert [s["disposition"] for s in steps[-2:]]==[
        "CLEAR_CONTENT_KEEP_REVISION","CLEAR_CONTENT_KEEP_IDENTITY"]
    assert all(s["scope_columns"][:2]==["user_id","instance_id"] for s in steps)
    assert steps[3]["scope_columns"][-1]=="target_memory_id"
    assert steps[4]["scope_columns"][-1]=="approved_memory_id"
    assert all(not s["clear_fields"] and s["future_content_state"] is None for s in steps[:6])
    assert steps[-2]["clear_fields"]==["value_text","confidence","source_turn_at","source_quote","source_id"]
    assert steps[-1]["clear_fields"]==["memory_kind","subject_key","predicate_key","value_text","confidence",
        "epistemic_status","privacy_class","source_turn_at","source_quote","source_id","expires_at"]
    assert all(s["future_content_state"]=="TOMBSTONE" for s in steps[-2:])
    for change in ({"memory_records":0},{"memory_records":True},{"memory_records":1.0},
                   {"memory_revisions":0},{"memory_claim_support":257},
                   {"memory_model_candidates":"0"},{"memory_meaning_components":-1},
                   {"events":1}):
        with pytest.raises(ValidationError):
            DirectMemoryRemovalCounts(**{**c.model_dump(),**change})


def test_future_receipt_is_owner_only_and_exact():
    req=target()
    c=counts()
    fields=dict(user_id=uuid4(),instance_id=uuid4(),principal_id=uuid4(),request_id=uuid4(),
        target=req,policy_ref=uuid4(),inventory_ref=uuid4(),fresh_authorization_ref=uuid4(),
        manifest_sha256="0"*64,approval_sha256="1"*64,expected_counts=c,affected_counts=c,fence_revision=8,
        event_id=uuid4(),logical_owner_removal_committed=True)
    receipt=MemoryOwnerRemovalReceiptContract(**fields)
    assert MemoryOwnerRemovalReceiptContract.model_validate_json(receipt.model_dump_json())==receipt
    assert receipt.scope=="DIRECT_MEMORY_LIVE_ROWS_ONLY" and not receipt.erasure_confirmed
    for extra in ({"affected_counts":c.model_copy(update={"memory_claim_support":1})},
                  {"expected_counts":c.model_copy(update={"memory_revisions":3}),
                   "affected_counts":c.model_copy(update={"memory_revisions":3})},
                  {"fence_revision":9},{"request_id":req.preparation_request_id},
                  {"request_id":req.erasure_request_id},{"manifest_sha256":"bad"},{"approval_sha256":"bad"},
                  {"logical_owner_removal_committed":False},{"logical_owner_removal_committed":1},
                  {"erasure_confirmed":True},{"propagation_complete":True},
                  {"physical_erasure_confirmed":True},{"scope":"ALL_COPIES"},
                  {"execution_authorized":True}):
        with pytest.raises(ValidationError):
            MemoryOwnerRemovalReceiptContract(**{**fields,**extra})
    with pytest.raises(ValidationError):
        MemoryOwnerRemovalReceiptContract(**{k:v for k,v in fields.items()
                                             if k!="logical_owner_removal_committed"})
