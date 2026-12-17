"""Read-only startup model metadata from the owning local supervisor.

No DSN, environment dump, prompts, credentials, or inference. Registry mode
reports workload binding, never guesses a selected profile.
"""
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from .legacy_inference import legacy_inference_settings

Role = Literal["conversation","summary","cognition","goal-evaluation"]
BINDINGS = (
    ("conversation", "CONVERSATION", ("CONVERSATION",), None),
    ("summary", "SUMMARY", ("SHORT_SUMMARY","LONG_SUMMARY"), "SUMMARY_MODEL"),
    ("cognition", "COGNITIVE_REFLECTION", ("COGNITIVE_REFLECTION",), "COGNITIVE_MODEL"),
    ("goal-evaluation", "GOAL_EVALUATION", ("GOAL_EVALUATION",), "OLLAMA_MODEL"),
)


class ModelBinding(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True,hide_input_in_errors=True)
    role: Role
    workloads: tuple[Literal["CONVERSATION","SHORT_SUMMARY","LONG_SUMMARY",
                            "COGNITIVE_REFLECTION","GOAL_EVALUATION"],...]
    configured: bool
    model: str | None=Field(default=None,pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
    timeout_seconds: int | None=Field(default=None,ge=1,le=300)
    thinking: Literal["default","on","off"] | None=None


class RuntimeModelSettings(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True,hide_input_in_errors=True)
    routing: Literal["legacy","registry"]
    bindings: tuple[ModelBinding,...]=Field(max_length=4)


class RuntimeModelReport(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True,hide_input_in_errors=True)
    state: Literal["RUNNING","DRAINING","UNAVAILABLE"]
    settings: RuntimeModelSettings | None=None
    worker_states: dict[Role,Literal["PROCESS_ALIVE","NOT_RUNNING","SPAWN_FAILED","RESTART_LIMIT"]]=Field(default_factory=dict)


def startup_model_settings(model,registry,workers,env):
    rows=[]
    for role,workload,workloads,override in BINDINGS:
        configured=role=="conversation" or role in workers
        fields={}
        if configured and not registry:
            chosen=(env.get(override) or model) if override else model
            options=legacy_inference_settings(workload,env)
            # Do not expose arbitrary strings, URLs with credentials or
            # invalid model identifiers through a new metadata surface.
            fields=dict(model=chosen if isinstance(chosen,str) and re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}",chosen) else None,
                timeout_seconds=options["timeout_seconds"],
                thinking={None:"default",True:"on",False:"off"}[options["thinking"]])
        rows.append(ModelBinding(role=role,workloads=workloads,configured=configured,**fields))
    return RuntimeModelSettings(routing="registry" if registry else "legacy",bindings=tuple(rows))
