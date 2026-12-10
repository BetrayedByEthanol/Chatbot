"""Source identity for delegated goals. Neither helper grants delegation."""


def inherited_approval(parent):
    return parent.get("admin_approval_id") or parent.get("inherited_admin_approval_id")


def delegated_source_payload(parent):
    aid=inherited_approval(parent)
    if aid is not None:
        return {"source_turn_id":None,"inherited_admin_approval_id":str(aid)}
    return {"source_turn_id":str(parent["source_turn_id"])}


def delegated_payload_matches(goal,payload):
    aid=goal.get("inherited_admin_approval_id")
    if aid is not None:
        return ("source_turn_id" in payload and payload["source_turn_id"] is None
                and payload.get("inherited_admin_approval_id")==str(aid))
    return (payload.get("source_turn_id")==str(goal["source_turn_id"])
            and payload.get("inherited_admin_approval_id") is None)
