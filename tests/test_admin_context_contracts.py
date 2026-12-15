"""ADM-3B: only actual retained formatted sources can be response-linked."""
from uuid import uuid4

from persona_agent.diagnostics import DiagnosticCode, RetrievalSource
from persona_agent.processing_diagnostics import (
    AssemblyTrace, Category, Decision, ProcessingObservation, committed_topic_observations,
)


def test_rank_selection_is_not_incorporation_and_replaced_block_is_excluded():
    ledger=AssemblyTrace(True)
    source=uuid4()
    ledger.add(Category.TOPIC_RECALL,300,800)
    def row(decision,rank=None):
        return ProcessingObservation(Category.TOPIC_RECALL,decision,30,800,
            code=DiagnosticCode.RETRIEVAL_CANDIDATE,source_type=RetrievalSource.EPISODE,
            source_id=source,rank=rank)
    ledger.retrieval([row(Decision.SELECTED,1),row(Decision.FORMATTING_EXCLUDED)])
    assert committed_topic_observations(ledger.finish())==()
    formatted=row(Decision.TRUNCATED)
    ledger.retrieval([formatted])
    assert committed_topic_observations(ledger.finish())==(formatted,)
    final=ledger.fork()
    final.replaced(120)
    assert committed_topic_observations(final.finish())==()
    assert committed_topic_observations(ledger.finish())==(formatted,)


def test_commit_observation_bound_does_not_change_assembly():
    ledger=AssemblyTrace(True)
    ledger.add(Category.TOPIC_RECALL,600,1000)
    rows=[ProcessingObservation(Category.TOPIC_RECALL,Decision.INCLUDED,20,900,
            code=DiagnosticCode.RETRIEVAL_CANDIDATE,source_type=RetrievalSource.USER_MEMORY,
            source_id=uuid4()) for _ in range(7)]
    ledger.retrieval(rows)
    before=ledger.finish()
    assert committed_topic_observations(before)==tuple(rows[:4])
    assert ledger.finish()==before
