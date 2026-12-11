"""Driver-free fixed grant actions and cursor contracts."""
from uuid import uuid4
import pytest
from persona_agent.local_admin_core import normalized_change,UserAdmin,ClientError
from persona_agent.local_admin_ui import action_fields,form_change
from persona_agent.operational_admin_contracts import CHANGE

@pytest.mark.parametrize("kind",["RESEARCH_GRANT","SYNTHESIS_GRANT"])
def test_exact_grant_withdrawal_form_and_cursor(kind):
    target=str(uuid4())
    action="REVOKE_"+kind
    values={"target_id":target,"expected_version":"1"}
    assert set(values)=={row[0] for row in action_fields(action)}
    assert normalized_change(action,form_change(action,values))=={
        "action":action,"target_id":target,"expected_version":1}
    for invalid in (0,2,True,"1"):
        with pytest.raises(ValueError):
            CHANGE.validate_python({"action":action,"target_id":target,"expected_version":invalid})
    for extra in ("actor","user_id","instance_id","permission","force","operation_type"):
        with pytest.raises(ValueError):
            CHANGE.validate_python({"action":action,"target_id":target,"expected_version":1,extra:"forged"})
    calls=[]
    user=UserAdmin(None,"synthetic-bearer",send=lambda req:calls.append(req) or {
        "type":"operational_admin_health","instance_id":str(uuid4()),"generation":1})
    cursor={"kind":kind,"target_id":target}
    user.read("health",after_research_grant=cursor)
    assert calls[-1]["after_research_grant"]==cursor
    with pytest.raises(ClientError):
        user.read("target",target=target,after_research_grant=cursor)
