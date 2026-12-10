"""Text-free, dispatch-specific host context accounting.

Character allocation is not provider token usage. Never prorate provider tokens
across categories or reconstruct historical prompts from current state.
"""
from collections import Counter

from .diagnostics import DiagnosticCode, ProcessingDecision


def context_allocation(messages, *, wire_messages=None, observations=(), schema_chars=0):
    """Count content only; schema characters are separate from message content.

    Owner assembly observations may be incomplete on specialized paths. Use
    them only when their retained counts reconcile with actual role totals.
    Otherwise fall back to exact role counts rather than invent attribution.
    """
    base = tuple(messages)
    wire = tuple(wire_messages) if wire_messages is not None else base
    total = sum(len(m.content) for m in wire)
    base_total = sum(len(m.content) for m in base)
    system = sum(len(m.content) for m in base if m.role == "system")
    history = sum(len(m.content) for m in base if m.role != "system")
    components = Counter()
    limits = {}
    for o in observations:
        if o.code is not DiagnosticCode.CONTEXT_COMPONENT:
            continue
        if o.decision in (ProcessingDecision.INCLUDED, ProcessingDecision.TRUNCATED):
            components[o.category.value] += o.chars
        if o.budget is not None:
            limits[o.category.value] = o.budget
    history_count = components["CURRENT_INPUT"] + components["RECENT_HISTORY"]
    system_count = sum(v for k,v in components.items()
                       if k not in ("CURRENT_INPUT","RECENT_HISTORY"))
    if (observations and history_count == history and system_count <= system
            and system_count > 0):
        components["UNATTRIBUTED_SYSTEM"] += system-system_count
        basis = "OWNER_COMPONENTS"
    else:
        components = Counter()
        for m in base:
            components["ROLE_"+m.role.upper()] += len(m.content)
        limits = {}
        basis = "MESSAGE_ROLES"
    if wire != base:
        if len(wire)==len(base)+1 and wire[0].role=="system" and wire[1:]==base:
            components["GATEWAY_ENRICHMENT"] += len(wire[0].content)
        elif total >= base_total and len(wire)==len(base) and all(
                a.role==b.role and a.content in b.content for a,b in zip(base,wire)):
            components["GATEWAY_ENRICHMENT"] += total-base_total
        else:
            components = Counter()
            for m in wire:
                components["ROLE_"+m.role.upper()] += len(m.content)
            limits = {}
            basis = "MESSAGE_ROLES"
    assert sum(components.values()) == total
    return {"version":1,"unit":"characters","basis":basis,
            "message_count":len(wire),"message_chars":total,
            "schema_chars":schema_chars,
            "categories":dict(sorted((k,v) for k,v in components.items() if v)),
            "category_limits_chars":limits}
