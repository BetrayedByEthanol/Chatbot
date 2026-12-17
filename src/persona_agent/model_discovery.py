"""Bounded installed-model discovery, never a provider inference or pull."""
import json
import re
from typing import Literal
from urllib.request import Request
from pydantic import Field
from .model_registry_contracts import Contract, LOCAL_ENDPOINTS


class InstalledModelsRequest(Contract):
    endpoint: Literal["http://127.0.0.1:11434","http://[::1]:11434"]


class InstalledModel(Contract):
    model: str=Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
    size_bytes: int | None=Field(default=None,ge=0,le=2**53-1)


class InstalledModels(Contract):
    endpoint: Literal["http://127.0.0.1:11434","http://[::1]:11434"]
    status: Literal["AVAILABLE","UNAVAILABLE","INVALID_RESPONSE"]
    models: tuple[InstalledModel,...]=Field(default=(),max_length=128)
    truncated: bool=False


def discover_installed_models(endpoint):
    if endpoint not in LOCAL_ENDPOINTS:
        raise ValueError("unsupported local discovery endpoint")
    # Same numeric allowlist, no redirects and no ambient proxy credentials.
    from .registered_model_gateway import restricted_open
    try:
        with restricted_open(Request(endpoint+"/api/tags",method="GET"),timeout=3) as response:
            raw=response.read(524289)
    except Exception:
        return InstalledModels(endpoint=endpoint,status="UNAVAILABLE")
    try:
        if len(raw)>524288:
            raise ValueError("oversized catalog")
        data=json.loads(raw)
        rows=data["models"]
        if not isinstance(rows,list):
            raise ValueError("invalid catalog")
        models={}
        for row in rows:
            if not isinstance(row,dict):
                raise ValueError("invalid catalog entry")
            name=row.get("model") or row.get("name")
            if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}",name):
                continue
            size=row.get("size")
            models[name]=InstalledModel(model=name,size_bytes=size if type(size) is int and 0<=size<=2**53-1 else None)
        ordered=sorted(models.values(),key=lambda m:m.model)
        return InstalledModels(endpoint=endpoint,status="AVAILABLE",models=tuple(ordered[:128]),
                               truncated=len(ordered)>128)
    except (ValueError,TypeError,KeyError,UnicodeError):
        return InstalledModels(endpoint=endpoint,status="INVALID_RESPONSE")
