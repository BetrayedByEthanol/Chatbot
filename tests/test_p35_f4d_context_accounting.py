from persona_agent.context_accounting import context_allocation
from persona_agent.conversation_contracts import ModelMessage
from persona_agent.diagnostics import ContextCategory as C, ProcessingDecision as D
from persona_agent.processing_diagnostics import ProcessingObservation as O


def test_owner_categories_reconcile_with_wire_and_exclude_discarded_components():
    messages=(ModelMessage("system","abcdef"),ModelMessage("user","éx"))
    wire=(ModelMessage("system","wrapper"),*messages)
    value=context_allocation(messages,wire_messages=wire,observations=(
        O(C.BASE,D.INCLUDED,3,10),O(C.MEMORY,D.REPLACED,50,50),
        O(C.CURRENT_INPUT,D.TRUNCATED,2,4)),schema_chars=25)
    assert value["basis"]=="OWNER_COMPONENTS"
    assert value["categories"]=={"BASE":3,"CURRENT_INPUT":2,
        "GATEWAY_ENRICHMENT":7,"UNATTRIBUTED_SYSTEM":3}
    assert value["message_chars"]==15 and value["schema_chars"]==25
    assert sum(value["categories"].values())==value["message_chars"]


def test_inconsistent_owner_counts_fall_back_to_roles():
    value=context_allocation((ModelMessage("system","x"),ModelMessage("user","ab")),
        observations=(O(C.BASE,D.INCLUDED,10),O(C.CURRENT_INPUT,D.INCLUDED,2)))
    assert value["basis"]=="MESSAGE_ROLES"
    assert value["categories"]=={"ROLE_SYSTEM":1,"ROLE_USER":2}
    assert value["category_limits_chars"]=={}
