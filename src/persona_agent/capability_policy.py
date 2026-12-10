"""Scoped negative authorization gate for registered tool execution.

Default enabled preserves legacy deployment behavior; enabling removes a
restriction, never supplies the separate owner/user execution grant.
"""
import json
from uuid import uuid4,uuid5,NAMESPACE_URL
from .tool_contracts import TIME_TOOL,SLOW_TOOL,PROCEDURE_AGENT_OPERATION
from .external_research_contracts import RESEARCH_OPERATIONS
from .runtime import PermissionDenied,VersionConflict

OPERATION_CAPABILITIES=(SLOW_TOOL,PROCEDURE_AGENT_OPERATION,*RESEARCH_OPERATIONS)
MANAGED_CAPABILITIES=(TIME_TOOL,*OPERATION_CAPABILITIES)


class CapabilityRestricted(PermissionDenied):
    """Registered tool disabled or its admitted revision has been retired."""


def capability_id(name):
    if name not in MANAGED_CAPABILITIES:
        raise ValueError("unregistered managed capability")
    return uuid5(NAMESPACE_URL,f"persona-agent/operational-capability/{name}")


def capability_name(target_id):
    for name in MANAGED_CAPABILITIES:
        if capability_id(name)==target_id:
            return name
    raise PermissionDenied("managed capability unavailable")


def _lock(cur,uid,iid,name,*,write=False):
    function="pg_advisory_xact_lock" if write else "pg_advisory_xact_lock_shared"
    cur.execute(f"SELECT {function}(hashtextextended(%s,0))",
                (f"operational-capability:{uid}:{iid}:{name}",))


def policy(cur,uid,iid,name):
    if name not in MANAGED_CAPABILITIES:
        raise ValueError("unregistered managed capability")
    cur.execute("""SELECT revision,enabled,event_id FROM operational_capability_policy
                   WHERE user_id=%s AND instance_id=%s AND capability=%s""",(uid,iid,name))
    row=cur.fetchone()
    revision,enabled,event=(row["revision"],row["enabled"],row["event_id"]) if row else (0,True,None)
    return {"target_id":capability_id(name),"capability":name,"version":revision,
            "status":"ENABLED" if enabled else "DISABLED","event_id":event,
            "dispatch_authorized":False}


def policy_view(cur,uid,iid,name):
    own=policy(cur,uid,iid,name)
    required=(SLOW_TOOL,) if name==PROCEDURE_AGENT_OPERATION else ()
    own["requires_enabled_capabilities"]=list(required)
    own["effective_enabled"]=(own["status"]=="ENABLED" and
        all(policy(cur,uid,iid,k)["status"]=="ENABLED" for k in required))
    return own


def operation_capability_current(cur,row):
    """Recovery observation only. Retired revisions cannot become current again.

    Do not hold a policy lock while acquiring recovery resource locks.
    Actual admission and dispatch still use the locked gate.
    """
    name=row["operation_type"]
    if name not in OPERATION_CAPABILITIES:
        return True
    own=policy(cur,row["user_id"],row["instance_id"],name)
    if own["status"]!="ENABLED" or own["version"]!=row["capability_policy_revision"]:
        return False
    if name==PROCEDURE_AGENT_OPERATION:
        underlying=policy(cur,row["user_id"],row["instance_id"],SLOW_TOOL)
        return (underlying["status"]=="ENABLED"
                and underlying["version"]==row["underlying_capability_revision"])
    return True


def require_enabled(cur,uid,iid,name):
    _lock(cur,uid,iid,name)
    row=policy(cur,uid,iid,name)
    if row["status"]!="ENABLED":
        raise CapabilityRestricted("registered capability disabled")
    return row["version"]


def admission_revisions(cur,uid,iid,operation_type):
    if operation_type not in OPERATION_CAPABILITIES:
        return 0,0
    # Fixed order across every gate: Procedure route then shared tool.
    revision=require_enabled(cur,uid,iid,operation_type)
    underlying=(require_enabled(cur,uid,iid,SLOW_TOOL)
                if operation_type==PROCEDURE_AGENT_OPERATION else 0)
    return revision,underlying


def require_operation_capability(cur,row):
    name=row["operation_type"]
    if name in OPERATION_CAPABILITIES:
        revisions=admission_revisions(cur,row["user_id"],row["instance_id"],name)
        if revisions!=(row["capability_policy_revision"],row["underlying_capability_revision"]):
            raise CapabilityRestricted("operation capability approval revision retired")


def set_capability_in_transaction(cur,actor,iid,target_id,expected_version,enabled,request_id,audit):
    """Fixed administrative policy owner; caller owns exact approval receipt."""
    uid=actor.user_id
    name=capability_name(target_id)
    _lock(cur,uid,iid,name,write=True)
    old=policy(cur,uid,iid,name)
    if old["version"]!=expected_version:
        raise VersionConflict("capability policy changed")
    if (old["status"]=="ENABLED")==enabled:
        raise VersionConflict("capability policy already in requested state")
    revision=expected_version+1
    stream=uuid5(NAMESPACE_URL,f"persona-agent/capability-policy/{uid}/{iid}")
    cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                   VALUES(%s,%s,%s,'capability-policy') ON CONFLICT(stream_id) DO NOTHING""",
                (stream,uid,iid))
    cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                   WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",
                (stream,uid,iid))
    seq=cur.fetchone()
    if seq is None:
        raise PermissionDenied("capability policy stream unavailable")
    event=uuid4()
    detail={"capability":name,"target_id":str(target_id),"revision":revision,
            "enabled":enabled,**audit}
    cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,
                   stream_id,stream_sequence,source_id,trust_level,correlation_id,payload)
                   VALUES(%s,'capability.policy.changed.v1',1,%s,%s,%s,%s,%s,
                   'AUTHENTICATED_USER',%s,%s::jsonb)""",
                (event,uid,iid,stream,seq["last_sequence"],actor.source_id,request_id,json.dumps(detail)))
    cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)",(uuid4(),event))
    cur.execute("""INSERT INTO operational_capability_policy(user_id,instance_id,capability,revision,
                   enabled,request_id,event_id) VALUES(%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(user_id,instance_id,capability) DO UPDATE SET
                   revision=excluded.revision,enabled=excluded.enabled,request_id=excluded.request_id,
                   event_id=excluded.event_id,updated_at=clock_timestamp()""",
                (uid,iid,name,revision,enabled,request_id,event))
    return ("ENABLED" if enabled else "DISABLED"),event,revision
