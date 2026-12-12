"""Fixed application ingress for two Procedure-owned next-epoch retries."""
from typing import Literal
from uuid import UUID
from pydantic import Field
from .model_registry_contracts import Contract
from .procedure_agent_contracts import RenewBackgroundAgentStepCommand,RetryBlockedBackgroundAgentStepCommand

class PreviewProcedureRetry(Contract):
    action:Literal["procedure_retry_preview"]
    request_id:UUID
    source_operation_id:UUID
    evidence_turn_id:UUID
    evidence_quote:str=Field(min_length=1,max_length=300)

class ApplyProcedureRetry(Contract):
    action:Literal["procedure_retry_apply"]
    command:RenewBackgroundAgentStepCommand|RetryBlockedBackgroundAgentStepCommand


class ReadProcedureRetryReceipt(Contract):
    action:Literal["procedure_retry_receipt"]
    operation_id:UUID
