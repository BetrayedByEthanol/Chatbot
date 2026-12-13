"""Fixed cross-owner identity and review contracts."""
from datetime import datetime,timezone,timedelta
from uuid import uuid4
import pytest
from pydantic import ValidationError
from persona_agent.memory_cross_owner_contracts import (
    CrossOwnerReview,CrossOwnerReconciliation,DependencyIdentity,DependencyDecision,OWNERS)
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest


def fields():
    return dict(target=MemoryRemovalPlanRequest(memory_id=uuid4(),erasure_request_id=uuid4(),
        requested_version=2,preparation_request_id=uuid4(),expected_review_revision=1,
        expected_historical_revision=7),expected_governance_revision=1)


def review_fields():
    return dict(**fields(),request_id=uuid4(),owner="CONVERSATION",expected_inventory_sha256="0"*64,
        owner_approval_ref=uuid4(),dependency_assessment_ref=uuid4(),
        expires_at=datetime.now(timezone.utc)+timedelta(hours=1),
        decisions=[dict(identity=dict(surface="response",object_id=uuid4()),
            disposition="PRESERVE_WITH_REVIEW",evidence_ref=uuid4()),
            dict(identity=dict(surface="source_turn",object_id=uuid4()),
            disposition="EXCLUDE_FROM_RECALL_REQUIRED",evidence_ref=uuid4())])


def test_exact_owner_review_canonical_and_no_execution_claim():
    data=review_fields()
    review=CrossOwnerReview(**data)
    assert CrossOwnerReview.model_validate_json(review.model_dump_json())==review
    assert CrossOwnerReview(**{**data,"decisions":list(reversed(data["decisions"]))})==review
    for extra in ({"decisions":[data["decisions"][0]]*2},{"owner":"GOAL"},
                  {"expected_governance_revision":True},{"expected_inventory_sha256":"bad"},
                  {"contract_version":True},{"expires_at":datetime.now()},
                  {"expires_at":1234567890},{"execution_authorized":True},
                  {"dependency_closure_complete":True},
                  {"request_id":data["target"].preparation_request_id}):
        with pytest.raises(ValidationError):
            CrossOwnerReview(**{**data,**extra})
    assert CrossOwnerReview(**{**data,"decisions":[]}).decisions==()
    ids=[uuid4(),uuid4()]
    request=CrossOwnerReconciliation(**fields(),review_ids=ids)
    assert list(request.review_ids)==sorted(ids)
    with pytest.raises(ValidationError):
        CrossOwnerReconciliation(**fields(),review_ids=[ids[0],ids[0]])
    with pytest.raises(ValidationError):
        CrossOwnerReconciliation(**fields(),review_ids=[uuid4() for _ in range(len(OWNERS)+1)])


def test_composite_identity_and_owner_specific_dispositions():
    oid=uuid4()
    for bad in (dict(surface="unknown",object_id=oid),
                dict(surface="template_version",object_id=oid),
                dict(surface="response",object_id=oid,revision=1),
                dict(surface="task_dependency",object_id=oid),
                dict(surface="goal",object_id=oid,related_id=uuid4())):
        with pytest.raises(ValidationError):
            DependencyIdentity(**bad)
    a=DependencyIdentity(surface="template_version",object_id=oid,revision=1)
    b=DependencyIdentity(surface="template_version",object_id=oid,revision=2)
    assert a.key()!=b.key()
    for surface,extra,disposition in (
        ("emotion_state",{},"OWNER_REMOVE_OR_REDACT_REQUIRED"),
        ("goal",{},"OWNER_REMOVE_OR_REDACT_REQUIRED"),
        ("template_version",{"revision":1},"OWNER_REMOVE_OR_REDACT_REQUIRED"),
        ("provider_store",{},"PRESERVE_WITH_REVIEW"),
        ("response",{},"EXTERNAL_NO_COPY_ATTESTED")):
        with pytest.raises(ValidationError):
            DependencyDecision(identity=DependencyIdentity(surface=surface,object_id=oid,**extra),
                disposition=disposition,evidence_ref=uuid4())
    external=DependencyDecision(identity=DependencyIdentity(surface="provider_store",object_id=oid),
        disposition="EXTERNAL_NO_COPY_ATTESTED",evidence_ref=uuid4())
    assert external.disposition=="EXTERNAL_NO_COPY_ATTESTED"
