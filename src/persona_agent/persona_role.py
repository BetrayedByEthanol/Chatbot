"""Persona Runtime definition reads and revision fences.

Readers lock only the definition row, never over model/tool I/O.
The trusted writer takes its non-key exclusive lock and no selection locks.
"""
from .persona_role_contracts import PersonaRoleSpec,DEFAULT_ROLE,role_prompt
from .runtime import PermissionDenied


def role_state(cur,user_id,instance_id,*,lock="SHARE"):
    if lock not in ("SHARE","NO KEY UPDATE",None):
        raise ValueError("invalid persona definition lock")
    cur.execute("""SELECT p.id AS persona_id,p.stable_key,p.role_revision
                   FROM persona_instances i JOIN persona_definitions p ON p.id=i.persona_id
                   WHERE i.user_id=%s AND i.id=%s"""+(" FOR "+lock+" OF p" if lock else ""),
                (user_id,instance_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("persona definition unavailable")
    return row


def role_spec(cur,state):
    revision=state["role_revision"]
    if revision==0:
        return DEFAULT_ROLE
    cur.execute("""SELECT spec FROM persona_role_revisions
                   WHERE persona_id=%s AND revision=%s""",(state["persona_id"],revision))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("approved persona role revision unavailable")
    return PersonaRoleSpec.model_validate(row["spec"])


def role_snapshot(cur,user_id,instance_id):
    state=role_state(cur,user_id,instance_id)
    revision=state["role_revision"]
    return revision,role_prompt(role_spec(cur,state),revision) if revision else ""


def role_revision_matches(cur,user_id,instance_id,revision):
    return role_state(cur,user_id,instance_id)["role_revision"]==revision


def require_role_response(cur,user_id,instance_id,response_id):
    """Preserve delivered history; reject replay or delivery of obsolete generated output."""
    from .conversation_contracts import InvalidatedResponse
    cur.execute("""SELECT role_revision,delivery_status FROM conversation_responses
                   WHERE response_id=%s AND user_id=%s AND instance_id=%s""",
                (response_id,user_id,instance_id))
    response=cur.fetchone()
    if response is None:
        raise InvalidatedResponse("response role scope unavailable")
    if (response["delivery_status"]=="GENERATED" and
            not role_revision_matches(cur,user_id,instance_id,response["role_revision"])):
        raise InvalidatedResponse("response persona role revision retired")


def epoch_role_current(cur,user_id,instance_id,epoch):
    """Check departure's immutable pin under the definition SHARE fence.

    Legacy revision-zero fixtures/epochs keep their pre-existing owner gates.
    A configured definition never treats an absent epoch pin as current.
    """
    state=role_state(cur,user_id,instance_id)
    cur.execute("""SELECT role_revision FROM background_preparation_epochs
                   WHERE user_id=%s AND instance_id=%s AND background_epoch=%s""",
                (user_id,instance_id,epoch))
    row=cur.fetchone()
    return state["role_revision"]==(row["role_revision"] if row is not None else 0)
