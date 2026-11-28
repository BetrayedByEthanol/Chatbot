"""Host-only bounded Relationship approach projection."""
from dataclasses import dataclass
from uuid import UUID

from .learning_control_contracts import PredictiveFence


@dataclass(frozen=True)
class ApproachProjection:
    revision_id: UUID
    current_turn_id: UUID
    fence: PredictiveFence
    text: str
