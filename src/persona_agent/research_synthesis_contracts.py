"""Bounded licensed-source snapshots and unverified, quote-pinned synthesis."""
from dataclasses import dataclass
import json
from datetime import datetime
import unicodedata
from typing import Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator

from .external_research_contracts import ResearchReference,digest

LICENSES=frozenset({"https://creativecommons.org/licenses/by/4.0/",
                    "https://creativecommons.org/licenses/by/3.0/",
                    "https://creativecommons.org/publicdomain/zero/1.0/"})
MAX_PASSAGES=12
MAX_SOURCE_CHARS=6000
MAX_RESULT_CHARS=16000
SYNTHESIS_TTL_DAYS=7
SYNTHESIS_MAX_TOKENS=1536


class BoundedTextModel(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)

    @field_validator("*",mode="after")
    @classmethod
    def text_valid(cls,value):
        if isinstance(value,str) and (not value.strip() or value!=value.strip() or any(
                unicodedata.category(c) in ("Cc","Cf","Cs") for c in value)):
            raise ValueError("invalid bounded research text")
        return value


class SourcePassage(BoundedTextModel):
    ordinal:int=Field(ge=1,le=MAX_PASSAGES,strict=True)
    text:str=Field(min_length=20,max_length=600)
    section:str=Field(min_length=1,max_length=120)


class LicensedSource(BoundedTextModel):
    doi:str
    pmcid:str=Field(pattern=r"^PMC[0-9]{1,12}$")
    title:str=Field(min_length=1,max_length=300)
    authors:str=Field(min_length=1,max_length=1000)
    copyright_notice:str|None=Field(default=None,max_length=1000)
    excerpt_policy:Literal["NORMALIZED_EXCERPTS"]="NORMALIZED_EXCERPTS"
    license_url:str
    article_type:Literal["research-article","review-article"]
    passages:tuple[SourcePassage,...]=Field(min_length=1,max_length=MAX_PASSAGES)
    truncated:bool
    xml_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("doi")
    @classmethod
    def normalize_doi(cls,value):
        return ResearchReference.doi_shape(value)

    @model_validator(mode="after")
    def integrity(self):
        if (self.license_url not in LICENSES
                or tuple(p.ordinal for p in self.passages)!=tuple(range(1,len(self.passages)+1))
                or sum(len(p.text) for p in self.passages)>MAX_SOURCE_CHARS):
            raise ValueError("unsupported license or passage budget")
        return self

    @property
    def source_url(self):
        return "https://europepmc.org/articles/"+self.pmcid


class SynthesisClaim(BoundedTextModel):
    statement:str=Field(min_length=10,max_length=350)
    attribution:Literal["SOURCE_REPORT","INFERENCE"]
    passage_ordinal:int=Field(ge=1,le=MAX_PASSAGES,strict=True)
    quote:str=Field(min_length=20,max_length=240)


class StrategyDraft(BoundedTextModel):
    title:str=Field(min_length=1,max_length=120)
    approach:str=Field(min_length=10,max_length=600)
    suitability_note:str=Field(min_length=10,max_length=400)
    limitations:str=Field(min_length=10,max_length=600)
    quality_note:str=Field(min_length=10,max_length=400)
    risks:str=Field(min_length=10,max_length=400)
    claims:tuple[SynthesisClaim,...]=Field(min_length=1,max_length=4)


class SynthesisDraft(BoundedTextModel):
    draft:StrategyDraft|None
    abstention_reason:str|None=Field(max_length=400)

    @model_validator(mode="after")
    def outcome(self):
        if (self.draft is None)!=(self.abstention_reason is not None):
            raise ValueError("synthesis must return a draft or an abstention")
        return self


class SynthesisResult(BoundedTextModel):
    source:LicensedSource
    model_id:str=Field(min_length=1,max_length=128)
    synthesis:SynthesisDraft
    input_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def quotes_resolve(self):
        if self.synthesis.draft is not None:
            passages={p.ordinal:p.text for p in self.source.passages}
            for claim in self.synthesis.draft.claims:
                if claim.quote not in passages.get(claim.passage_ordinal,""):
                    raise ValueError("synthesis quote not found in exact source passage")
        return self


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))


def encode_synthesis(result):
    validated=SynthesisResult.model_validate(result)
    payload=canonical(validated.model_dump(mode="json"))
    if len(payload)>MAX_RESULT_CHARS:
        raise ValueError("synthesis result exceeds budget")
    return payload


def decode_synthesis(payload):
    if not isinstance(payload,str) or len(payload)>MAX_RESULT_CHARS:
        raise ValueError("synthesis result exceeds budget")
    parsed=SynthesisResult.model_validate_json(payload)
    if encode_synthesis(parsed)!=payload:
        raise ValueError("noncanonical synthesis result")
    return parsed


def synthesis_result_ref(synthesis_id,generation):
    return f"research-synthesis:{synthesis_id}:{generation}"


@dataclass(frozen=True)
class ResearchSynthesisView:
    synthesis_id:UUID
    goal_id:UUID
    goal_version:int
    status:str
    result:SynthesisResult|None=None
    claim_generation:int|None=None
    content_sha256:str|None=None
    retrieved_at:datetime|None=None
    expires_at:datetime|None=None
    independently_verified:Literal[False]=False
    strategy_selected:Literal[False]=False
