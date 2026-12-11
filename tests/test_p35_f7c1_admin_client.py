"""Driver-free fixed form and exact typed ingress regressions."""
from uuid import uuid4
import pytest
from persona_agent.local_admin_core import normalized_change
from persona_agent.local_admin_ui import action_fields,form_change
from persona_agent.operational_admin_contracts import CHANGE


def test_label_and_grant_forms_are_exact_and_authority_free():
    target=str(uuid4())
    values={"target_id":target,"expected_version":"0","new_label":"Garden assistant"}
    assert set(values)=={row[0] for row in action_fields("RENAME_PERSONA")}
    result=form_change("RENAME_PERSONA",values)
    assert normalized_change("RENAME_PERSONA",result)=={"action":"RENAME_PERSONA",
        "target_id":target,"expected_version":0,"new_label":"Garden assistant"}
    assert normalized_change("REVOKE_PROCEDURE_GRANT",{"target_id":target,"expected_version":1})=={
        "action":"REVOKE_PROCEDURE_GRANT","target_id":target,"expected_version":1}
    for action,fields in (("RENAME_PERSONA",{"target_id":target,"expected_version":0,"new_label":"Label"}),
                          ("REVOKE_PROCEDURE_GRANT",{"target_id":target,"expected_version":1})):
        for extra in ("actor","user_id","instance_id","role","permission","token"):
            with pytest.raises(ValueError):
                CHANGE.validate_python({"action":action,**fields,extra:"forged"})
    for version in (0,2,True,"1"):
        with pytest.raises(ValueError):
            CHANGE.validate_python({"action":"REVOKE_PROCEDURE_GRANT","target_id":target,"expected_version":version})


def test_procedure_grant_cursor_passes_through_only_health():
    from persona_agent.local_admin_core import UserAdmin,ClientError
    calls=[]
    user=UserAdmin(None,"synthetic-bearer",send=lambda req:calls.append(req) or {
        "type":"operational_admin_health","instance_id":str(uuid4()),"generation":1})
    cursor=str(uuid4())
    user.read("health",after_grant=cursor)
    assert calls[-1]["after_grant"]==cursor
    user.read("health")
    assert calls[-1]["after_grant"] is None
    with pytest.raises(ClientError):
        user.read("target",target=cursor,after_grant=cursor)
