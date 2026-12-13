"""Strict review inputs, no universal retention defaults or executable grant."""
from datetime import datetime,timezone,timedelta
from uuid import uuid4
import pytest
from pydantic import ValidationError

from persona_agent.retention_governance_contracts import (
    GOVERNANCE_CHANGE,ResidualMetadataPolicy,SetRetentionPolicy,OwnerDispositionReview,OwnerDispositionPin)
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest


def metadata():
    return ResidualMetadataPolicy(idempotency_keys="RETAIN_REVIEWED",
        source_event_keys="RETAIN_REVIEWED",source_labels="RETAIN_REVIEWED",
        delivery_diagnostics="RETAIN_REVIEWED",consumer_identifiers="RETAIN_REVIEWED",
        opaque_identity_reservations="RETAIN_REVIEWED",request_fingerprints="CLEAR_ON_REVIEWED_RETIREMENT")


def policy_fields():
    return dict(action="SET_POLICY",request_id=uuid4(),expected_revision=0,
        deployment_ref=uuid4(),policy_ref=uuid4(),legal_assessment_ref=uuid4(),
        hold_inventory_ref=uuid4(),metadata_assessment_ref=uuid4(),hold_inventory_reviewed=True,
        mode="ALLOW_EXACT_OWNER_REVIEW",minimum_request_age_seconds=0,
        valid_until=datetime.now(timezone.utc)+timedelta(days=1),residual_metadata=metadata())


def target():
    return MemoryRemovalPlanRequest(memory_id=uuid4(),erasure_request_id=uuid4(),
        requested_version=2,preparation_request_id=uuid4(),expected_review_revision=1,
        expected_historical_revision=2)


def test_policy_is_explicit_and_canonical():
    fields=policy_fields()
    policy=SetRetentionPolicy(**fields)
    assert GOVERNANCE_CHANGE.validate_json(policy.model_dump_json())==policy
    assert policy.residual_metadata.permits_review()
    assert not metadata().model_copy(update={"idempotency_keys":"BLOCK_PENDING_REMEDIATION"}).permits_review()
    for extra in ({"minimum_request_age_seconds":True},{"minimum_request_age_seconds":-1},
                  {"expected_revision":True},{"hold_inventory_reviewed":"true"},
                  {"valid_until":datetime.now()},{"valid_until":1234567890},
                  {"execution_authorized":True},{"residual_metadata":{}},{"mode":"AUTO_ERASE"}):
        with pytest.raises(ValidationError):
            SetRetentionPolicy(**{**fields,**extra})
    for key in ("minimum_request_age_seconds","residual_metadata","legal_assessment_ref","hold_inventory_ref"):
        with pytest.raises(ValidationError):
            SetRetentionPolicy(**{k:v for k,v in fields.items() if k!=key})
    with pytest.raises(ValidationError):
        GOVERNANCE_CHANGE.validate_python(dict(action="PLACE_HOLD",request_id=uuid4(),
            expected_revision=1,hold_id=uuid4(),basis_ref=uuid4())) # explicit scope required


def test_owner_review_exact_object_and_pin():
    request=target()
    fields=dict(request_id=uuid4(),target=request,expected_governance_revision=1,
        kind="DIRECT_MEMORY_REMOVE",object_id=request.memory_id,owner_approval_ref=uuid4(),
        metadata_review_ref=uuid4(),expires_at=datetime.now(timezone.utc)+timedelta(minutes=30))
    review=OwnerDispositionReview(**fields)
    assert OwnerDispositionReview.model_validate_json(review.model_dump_json())==review
    for extra in ({"object_id":uuid4()},{"candidate_origin":"EXPLICIT_EXTRACTION"},
                  {"kind":"CANDIDATE_ARCHIVE"},{"expected_governance_revision":0},
                  {"request_id":request.preparation_request_id},{"expires_at":datetime.now()},
                  {"execution_authorized":True},{"consumed":True},{"owner":"arbitrary"}):
        with pytest.raises(ValidationError):
            OwnerDispositionReview(**{**fields,**extra})
    candidate=OwnerDispositionReview(**{**fields,"kind":"CANDIDATE_ARCHIVE",
        "object_id":uuid4(),"candidate_origin":"EXPLICIT_EXTRACTION"})
    assert candidate.candidate_origin=="EXPLICIT_EXTRACTION"
    with pytest.raises(ValidationError):
        OwnerDispositionPin(governance_revision=1,policy_revision=2,
                            manifest_sha256="0"*64,object_sha256="1"*64)
