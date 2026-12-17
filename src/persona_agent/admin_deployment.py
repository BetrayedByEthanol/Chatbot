"""Narrow trusted deployment-profile edit; not a model registry owner."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool

class RoutingView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    routing: Literal["legacy","registry"]
    model: str
    revision: str=Field(pattern=r"^[a-f0-9]{64}$")

class RoutingEdit(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    routing: Literal["legacy","registry"]
    model: str=Field(max_length=160)
    expected_revision: str=Field(pattern=r"^[a-f0-9]{64}$")
    confirmed: StrictBool
