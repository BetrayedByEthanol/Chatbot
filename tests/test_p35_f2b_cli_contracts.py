"""No database/driver needed to validate CLI option contracts."""
from uuid import uuid4
import pytest
from persona_agent.developer_cli import build_parser,_validate,UsageError

@pytest.mark.parametrize("argv",[
    ["inspect","memory","--export"],
    ["inspect","operations","--private"],
    ["inspect","memory","--private","--limit","51"],
    ["inspect","prediction","--prediction",str(uuid4())],
    ["inspect","prediction","--private"],
    ["inspect","alignment"],
    ["inspect","task-status"],
    ["inspect","goal-status"],
    ["inspect","procedure-status"],
    ["inspect","retrieval"],
])
def test_invalid_private_or_exact_target_contract(argv):
    with pytest.raises(UsageError):
        _validate(build_parser().parse_args(argv))

@pytest.mark.parametrize("argv",[
    ["inspect","memory","--private"],
    ["inspect","goals","--private","--tree"],
    ["inspect","memory","--private","--export","--format","json"],
    ["inspect","prediction","--private","--prediction",str(uuid4())],
    ["inspect","alignment","--epoch","1","--after-task",str(uuid4())],
    ["inspect","retrieval","--turn",str(uuid4())],
    ["inspect","procedure-status","--run",str(uuid4())],
])
def test_valid_private_and_subsystem_options(argv):
    _validate(build_parser().parse_args(argv))
