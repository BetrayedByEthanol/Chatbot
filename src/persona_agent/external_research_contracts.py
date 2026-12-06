"""Fixed-provider external research, distinct from knowledge and verification."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re
import unicodedata
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field,field_validator

RESEARCH_OPERATION="research.crossref.v1"
SYNTHESIS_OPERATION="research.europe-pmc.synthesis.v1"
RESEARCH_OPERATIONS=(RESEARCH_OPERATION,SYNTHESIS_OPERATION)
SYNTHESIS_RESOURCE="cognition.llm"  # Same shared model pool as cognition/summary/evaluation.
RESEARCH_RESOURCE="research.external"
RESEARCH_TASK_CRITERION="Retrieve at least one current Crossref bibliographic reference for the approved query."
MAX_RESULTS=4
RESULT_TTL_DAYS=7
_DOI=re.compile(r"10\.\d{4,9}/[A-Za-z0-9._;()/+:-]{1,180}")

class ResearchReference(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True,strict=True)
    doi:str
    title:str=Field(min_length=1,max_length=300)
    # Metadata discovery only. No full abstract or arbitrary provider URL.
    publication_year:int|None=Field(default=None,ge=1000,le=3000)
    work_type:str=Field(min_length=1,max_length=80)

    @field_validator("doi")
    @classmethod
    def doi_shape(cls,value):
        if not _DOI.fullmatch(value):
            raise ValueError("unsupported DOI")
        return value.lower()

    @field_validator("title","work_type")
    @classmethod
    def text_shape(cls,value):
        if not value.strip() or any(unicodedata.category(c) in ("Cc","Cf","Cs") for c in value):
            raise ValueError("invalid reference metadata")
        return value

    @property
    def source_url(self):
        from urllib.parse import quote
        return "https://doi.org/"+quote(self.doi,safe="/")


def encode_references(references):
    if not isinstance(references,(list,tuple)) or len(references)>MAX_RESULTS:
        raise ValueError("invalid research result budget")
    rows=tuple(ResearchReference.model_validate(x) for x in references)
    if len({r.doi for r in rows})!=len(rows):
        raise ValueError("duplicate research DOI")
    return json.dumps([r.model_dump(mode="json") for r in rows],
                      sort_keys=True,separators=(",",":"),ensure_ascii=False)


def digest(payload):
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def result_ref(research_id,claim_generation):
    return f"external-research:{research_id}:{claim_generation}"


@dataclass(frozen=True)
class ExternalResearchView:
    research_id:UUID
    goal_id:UUID
    goal_version:int
    status:str
    references:tuple[ResearchReference,...]=()
    pins:tuple=()
    retrieved_at:datetime|None=None
    expires_at:datetime|None=None
    provider:str="CROSSREF"
    independently_verified:bool=False
    strategy_selected:bool=False
