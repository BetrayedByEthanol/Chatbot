"""Exact bundle contracts are canonical, bounded and never executable grants."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest
from persona_agent.memory_disposition_bundle_contracts import (
    DispositionBundleRequest,DispositionBundlePin,DispositionObject,BUNDLE_LIMIT)


def fields():
    return dict(request_id=uuid4(),target=MemoryRemovalPlanRequest(
        memory_id=uuid4(),erasure_request_id=uuid4(),requested_version=2,
        preparation_request_id=uuid4(),expected_review_revision=1,
        expected_historical_revision=2),expected_governance_revision=1,
        review_ids=[uuid4(),uuid4()])


def test_bundle_canonical_exact_review_members():
    data=fields()
    bundle=DispositionBundleRequest(**data)
    assert list(bundle.review_ids)==sorted(data["review_ids"])
    assert DispositionBundleRequest(**{**data,"review_ids":list(reversed(data["review_ids"]))})==bundle
    assert DispositionBundleRequest.model_validate_json(bundle.model_dump_json())==bundle
    assert DispositionBundleRequest(**{**data,"review_ids":[]}).review_ids==()
    for extra in ({"review_ids":[data["review_ids"][0]]*2},
                  {"review_ids":[uuid4() for _ in range(BUNDLE_LIMIT+1)]},
                  {"contract_version":True},{"contract_version":1.0},{"contract_version":2},
                  {"expected_governance_revision":True},{"expected_governance_revision":0},
                  {"request_id":data["review_ids"][0]},
                  {"request_id":data["target"].preparation_request_id},
                  {"execution_authorized":True},{"consumed":True},{"required_count":2}):
        with pytest.raises(ValidationError):
            DispositionBundleRequest(**{**data,**extra})


def test_exact_disposition_origin_and_bundle_pin():
    oid=uuid4()
    explicit=DispositionObject(kind="CANDIDATE_ARCHIVE",object_id=oid,candidate_origin="EXPLICIT_EXTRACTION")
    model=DispositionObject(kind="CANDIDATE_ARCHIVE",object_id=oid,candidate_origin="REVIEWED_MODEL")
    assert explicit.key()!=model.key()
    assert DispositionObject(kind="EVENT_RETIRE",object_id=oid).key()!=DispositionObject(
        kind="EVENT_CLEAR_PAYLOAD",object_id=oid).key()
    for data in (dict(kind="CANDIDATE_ARCHIVE",object_id=oid),
                 dict(kind="DELIVERY_RETIRE",object_id=oid,candidate_origin="EXPLICIT_EXTRACTION")):
        with pytest.raises(ValidationError):
            DispositionObject(**data)
    pin=dict(governance_revision=2,policy_revision=1,manifest_sha256="0"*64,
             inventory_sha256="1"*64,reviews_sha256="2"*64,required_count=1)
    assert DispositionBundlePin(**pin).required_count==1
    for extra in ({"required_count":0},{"required_count":True},{"required_count":BUNDLE_LIMIT+1},
                  {"policy_revision":3},{"inventory_sha256":"bad"},{"execution_authorized":True}):
        with pytest.raises(ValidationError):
            DispositionBundlePin(**{**pin,**extra})
