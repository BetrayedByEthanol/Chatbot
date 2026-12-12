"""Driver-free fixed diagnostic owner policy commands."""
from datetime import datetime,timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.diagnostic_retention_contracts import CHANGE,ApproveDiagnosticRetention,EraseCollectedDiagnostics

def base():
    return dict(request_id=uuid4(),expected_revision=0,policy_ref=uuid4(),
                inventory_ref=uuid4(),authorization_ref=uuid4())

def test_approval_is_explicit_bounded_and_not_a_generic_delete():
    fields=dict(base(),action="APPROVE_DIAGNOSTIC_RETENTION",max_age_seconds=300)
    policy=CHANGE.validate_python(fields)
    assert type(policy) is ApproveDiagnosticRetention
    assert CHANGE.validate_json(policy.model_dump_json())==policy
    for changes in ({"max_age_seconds":0},{"max_age_seconds":901},{"max_age_seconds":True},
                    {"max_age_seconds":"300"},{"max_age_seconds":None},{"expected_revision":True},
                    {"action":"ERASE_MEMORY"},{"table":"memory_records"},{"user_id":uuid4()},
                    {"policy_ref":None},{"inventory_ref":None},{"authorization_ref":None},
                    {"through":"2026-01-01T00:00:00Z"}):
        with pytest.raises(ValidationError):
            CHANGE.validate_python({**fields,**changes})
    for missing in ("max_age_seconds","policy_ref","inventory_ref","authorization_ref"):
        with pytest.raises(ValidationError):
            CHANGE.validate_python({k:v for k,v in fields.items() if k!=missing})

def test_exact_erase_requires_positive_revision_and_offset_aware_cutoff():
    fields=dict(base(),action="ERASE_COLLECTED_DIAGNOSTICS",expected_revision=1,
                through="2026-01-01T01:00:00+01:00")
    command=CHANGE.validate_python(fields)
    assert type(command) is EraseCollectedDiagnostics
    assert command.through==datetime(2026,1,1,tzinfo=timezone.utc)
    assert CHANGE.validate_json(command.model_dump_json())==command
    for changes in ({"expected_revision":0},{"through":"2026-01-01"},
                    {"through":"2026-01-01T00:00:00"},{"through":1700000000},
                    {"through":"1700000000"},{"through":None},{"max_age_seconds":120},
                    {"memory_id":uuid4()}):
        with pytest.raises(ValidationError):
            CHANGE.validate_python({**fields,**changes})
