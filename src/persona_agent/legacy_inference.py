"""Bounded deployment-local settings; independent of database drivers."""

def legacy_inference_settings(workload,env=None):
    """Explicit deployment-local timeout/thinking overrides; no registry fallback."""
    import os
    source=os.environ if env is None else env
    prefixes={"CONVERSATION":"CONVERSATION","SUMMARY":"SUMMARY",
              "COGNITIVE_REFLECTION":"COGNITION","GOAL_EVALUATION":"GOAL_EVALUATION"}
    if workload not in prefixes:
        raise ValueError("unsupported legacy inference workload")
    prefix="PERSONA_"+prefixes[workload]+"_"
    timeout=source.get(prefix+"TIMEOUT_SECONDS","25")
    thinking=source.get(prefix+"THINKING","default")
    if not isinstance(timeout,str) or len(timeout)>3 or not timeout.isascii() or not timeout.isdecimal() or not 1<=int(timeout)<=300:
        raise ValueError("invalid legacy inference timeout")
    if thinking not in ("default","on","off"):
        raise ValueError("invalid legacy thinking mode")
    return {"timeout_seconds":int(timeout),"thinking":{"default":None,"on":True,"off":False}[thinking]}
