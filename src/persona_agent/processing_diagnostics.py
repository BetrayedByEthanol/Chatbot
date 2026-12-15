"""Small, text-free observation ledger for actual context assembly.

This ledger is optional, local to a single preparation attempt and never
used to choose the prompt or grant authority. It is not a new memory store.
Only the final converged assembly is emitted; retrieval ranking describes
the actual bounded candidate pool, not all rows in the database.
"""
from dataclasses import dataclass,replace
from uuid import UUID

from .diagnostics import (
    ContextCategory as Category,ProcessingDecision as Decision,RetrievalSource,
    DiagnosticCode,DiagnosticDomain,DiagnosticReason,
)


@dataclass(frozen=True,slots=True)
class ProcessingObservation:
    category: Category
    decision: Decision
    chars: int = 0
    budget: int | None = None
    code: DiagnosticCode = DiagnosticCode.CONTEXT_COMPONENT
    source_type: RetrievalSource | None = None
    source_id: UUID | None = None
    rank: int | None = None
    score_millionths: int | None = None

    def emit(self,span,attempt):
        span.observe(DiagnosticDomain.MEMORY if self.code in (
                DiagnosticCode.RETRIEVAL_CANDIDATE,DiagnosticCode.RETRIEVAL_STAGE)
            else DiagnosticDomain.CONVERSATION,self.code,
            reason=DiagnosticReason.BUDGET if self.decision is Decision.BUDGET_EXCLUDED
                else DiagnosticReason.NOT_REQUIRED if self.decision is Decision.GATE_SKIPPED
                else DiagnosticReason.COMPLETED,
            context_category=self.category,processing_decision=self.decision,
            context_chars=self.chars,budget_chars=self.budget,
            source_type=self.source_type,source_id=self.source_id,
            candidate_rank=self.rank,candidate_score_millionths=self.score_millionths,
            attempt=attempt)


class AssemblyTrace:
    """Bounded fixed categories; no text, model output or callback retained."""
    def __init__(self,enabled=False,observations=()):
        self.enabled=enabled
        self.observations=list(observations) if enabled else []

    def fork(self):
        return AssemblyTrace(self.enabled,self.observations)

    def add(self,category,chars=0,budget=None,decision=None):
        if self.enabled:
            self.observations.append(ProcessingObservation(
                category,decision or (Decision.INCLUDED if chars else Decision.NO_CONTENT),
                max(0,chars),max(0,budget) if budget is not None else None))

    def replaced(self,chars):
        if self.enabled:
            self.observations=[replace(o,decision=Decision.REPLACED)
                if o.decision in (Decision.INCLUDED,Decision.TRUNCATED) else o
                for o in self.observations]
            self.add(Category.FALLBACK,chars)

    def retrieval(self,observations):
        if self.enabled:
            self.observations.extend(observations)

    def finish(self):
        return tuple(self.observations)


def retrieval_stage(observations,decision,*,budget=None,chars=0):
    if observations is not None:
        observations.append(ProcessingObservation(Category.TOPIC_RECALL,decision,
            chars,max(0,budget) if budget is not None else None,
            code=DiagnosticCode.RETRIEVAL_STAGE))


def retrieval_candidate(observations,row,rank,score,decision,*,budget,chars=0):
    if observations is not None and 1<=rank<=32:
        observations.append(ProcessingObservation(Category.TOPIC_RECALL,decision,chars,
            max(0,budget),code=DiagnosticCode.RETRIEVAL_CANDIDATE,
            source_type=RetrievalSource(row["source_type"]),source_id=row["source_id"],
            rank=rank,score_millionths=round(score*1_000_000)))



def committed_topic_observations(observations):
    """Bounded actual formatted sources in the retained final assembly.

    A ranked selection is not inclusion; formatting can reject it and the
    whole topic block can be replaced. The caller must separately establish
    successful inference and a non-replayed response commit.
    """
    retained=any(o.code is DiagnosticCode.CONTEXT_COMPONENT
        and o.category is Category.TOPIC_RECALL
        and o.decision in (Decision.INCLUDED,Decision.TRUNCATED)
        and o.chars>0 for o in observations)
    if not retained:
        return ()
    return tuple(o for o in observations
        if o.code is DiagnosticCode.RETRIEVAL_CANDIDATE
        and o.category is Category.TOPIC_RECALL
        and o.decision in (Decision.INCLUDED,Decision.TRUNCATED)
        and o.source_id is not None)[:4]
