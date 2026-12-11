"""Driver-free typed role specification and authority boundaries."""
from uuid import uuid4
import pytest
from persona_agent.persona_role_contracts import PersonaRoleSpec,ReplacePersonaRole,DEFAULT_ROLE,role_prompt

def test_role_exact_typed_contract():
    data=DEFAULT_ROLE.model_dump(mode="json")
    spec=PersonaRoleSpec.model_validate(data)
    assert "cannot grant execution authority" in role_prompt(spec,1)
    assert len(role_prompt(spec,1))<=2000
    for extra in ("stable_key","persona_id","permissions","actor","capabilities","configuration_revision"):
        with pytest.raises(ValueError):
            PersonaRoleSpec.model_validate({**data,extra:"forged"})
    for values in ([" "],["hello\nworld"],[],["x"]*7):
        with pytest.raises(ValueError):
            PersonaRoleSpec.model_validate({**data,"commitments":values})
    for version in (-1,True,"1"):
        with pytest.raises(ValueError):
            ReplacePersonaRole(persona_id=uuid4(),request_id=uuid4(),expected_revision=version,spec=spec)

def test_role_combined_prompt_limit():
    with pytest.raises(ValueError):
        PersonaRoleSpec(role="x"*80,purpose="x"*320,commitments=["x"*160]*6,authority_rules=["x"*160]*6)
