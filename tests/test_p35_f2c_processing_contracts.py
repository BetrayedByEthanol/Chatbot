"""Bounded processing observations do not become prompt or owner state."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from persona_agent.diagnostics import DiagnosticCode
from persona_agent.processing_diagnostics import AssemblyTrace, Category, Decision


def test_final_assembly_discards_replaced_prefix_without_mutating_previous_pass():
    ledger=AssemblyTrace(True)
    ledger.add(Category.BASE,100,512)
    ledger.add(Category.MEMORY,80,200)
    final=ledger.fork()
    final.replaced(90)
    final.add(Category.CURRENT_INPUT,50,100)
    assert [r.decision for r in ledger.finish()]==[Decision.INCLUDED,Decision.INCLUDED]
    assert [r.decision for r in final.finish()]==[
        Decision.REPLACED,Decision.REPLACED,Decision.INCLUDED,Decision.INCLUDED]
    assert sum(r.chars for r in final.finish() if r.decision==Decision.INCLUDED)==140
    disabled=AssemblyTrace()
    disabled.add(Category.MEMORY,100,200)
    assert disabled.finish()==()


def test_rank_observations_preserve_selected_values_and_explain_exclusions():
    pytest.importorskip("psycopg")
    from persona_agent.memory_retrieval import _rank_rows
    now=datetime.now(timezone.utc)
    rows=[]
    for i in range(7):
        rows.append(dict(source_type="USER_MEMORY",source_id=uuid4(),conversation_id=uuid4(),
            source_turn_id=uuid4(),source_turn_at=now,topic="fixture",
            excerpt="x"*1000 if i==0 else "value",epistemic_status="USER_REPORTED",
            confidence=1,record_version=1,lexical_score=0.12/(i+1)))
    observations=[]
    plain=_rank_rows(rows,6,800)
    observed=_rank_rows(rows,6,800,observations=observations)
    assert [(h.source_id,h.excerpt) for h in observed]==[(h.source_id,h.excerpt) for h in plain]
    assert len(observed)==4
    assert len(observations)==7 and [o.rank for o in observations]==list(range(1,8))
    assert observations[0].decision==Decision.BUDGET_EXCLUDED
    assert sum(o.decision==Decision.SELECTED for o in observations)==4
    assert sum(o.decision==Decision.SOURCE_CAP for o in observations)==2
    assert all(o.code==DiagnosticCode.RETRIEVAL_CANDIDATE for o in observations)
    assert "value" not in repr(observations)
