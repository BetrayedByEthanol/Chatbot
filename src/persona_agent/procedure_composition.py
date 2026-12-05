"""Bounded declarative run-plan materialization; no new execution engine.

A parent has its own local steps and up to four version-pinned shared leaves.
Only required Boolean/choice inputs may select a branch. No loops, inference,
runtime expressions, nested calls, private child definitions or tool grants.
"""
from typing import Callable
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field

from .procedure_contracts import (
    ProcedureDefinition,ProcedureStep,ParameterValue,procedure_content_hash,validate_variant,
)

MAX_EXPANDED_STEPS=20


class ProcedureComponentPin(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    alias:str
    template_id:UUID
    template_version:int=Field(ge=1)
    definition_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    included:bool


class ProcedurePathView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    definition_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    selected_step_ids:tuple[str,...]=Field(min_length=1,max_length=MAX_EXPANDED_STEPS)
    omitted_step_ids:tuple[str,...]=Field(max_length=MAX_EXPANDED_STEPS)
    components:tuple[ProcedureComponentPin,...]=Field(max_length=4)


def resolve_components(definition:ProcedureDefinition,
                       load:Callable[[UUID,int],ProcedureDefinition],*,
                       parent_template_id:UUID|None=None):
    """Validate all pins and the maximum expansion, even excluded leaves."""
    resolved={}
    ids={step.step_id for step in definition.steps}
    total=len(ids)
    for component in definition.components:
        if component.template_id==parent_template_id:
            raise ValueError("procedure cannot compose a version of itself")
        child=load(component.template_id,component.template_version)
        if child.components:
            raise ValueError("nested procedure composition is not supported")
        if child.runtime_optional_step is not None:
            raise ValueError("runtime branch cannot be embedded as a shared leaf")
        if definition.runtime_optional_step is not None and any(s.executor!="USER" for s in child.steps):
            raise ValueError("runtime branching currently supports USER-only procedures")
        total+=len(child.steps)
        if total>MAX_EXPANDED_STEPS:
            raise ValueError("expanded procedure step budget exceeded")
        for step in child.steps:
            sid=component.alias+"__"+step.step_id
            if len(sid)>40 or sid in ids:
                raise ValueError("composed procedure step identity collision or length")
            ids.add(sid)
        # Shared child inputs are fixed, publisher-reviewed literals. Never
        # inherit private parent parameters or mutate a child definition.
        rendered=validate_variant(child,component.parameters,{},None)
        resolved[component.alias]=(child,rendered)
    return resolved


def render_plan(definition:ProcedureDefinition,parameters:dict[str,ParameterValue],
                overrides:dict[str,str],reason:str|None,
                load:Callable[[UUID,int],ProcedureDefinition]
                )->tuple[tuple[ProcedureStep,...],ProcedurePathView|None]:
    local=validate_variant(definition,parameters,overrides,reason,_resolved_components=True)
    if not definition.components and not definition.step_conditions:
        return local,None
    resolved=resolve_components(definition,load)
    selected={step.step_id:step for step in local}
    output=[]
    omitted=[]
    pins=[]
    for step in definition.steps:
        if step.step_id in selected:
            output.append(selected[step.step_id])
        else:
            omitted.append(step.step_id)
        for component in definition.components:
            if component.after_step_id!=step.step_id:
                continue
            child,rendered=resolved[component.alias]
            include=component.condition is None or component.condition.matches(parameters)
            active={s.step_id for s in rendered} if include else set()
            pins.append(ProcedureComponentPin(alias=component.alias,template_id=component.template_id,
                template_version=component.template_version,definition_sha256=procedure_content_hash(child),
                included=include))
            omitted.extend(component.alias+"__"+s.step_id for s in child.steps if s.step_id not in active)
            if include:
                output.extend(s.model_copy(update={"step_id":component.alias+"__"+s.step_id})
                              for s in rendered)
    return tuple(output),ProcedurePathView(
        definition_sha256=procedure_content_hash(definition),
        selected_step_ids=tuple(s.step_id for s in output),omitted_step_ids=tuple(omitted),
        components=tuple(pins))
