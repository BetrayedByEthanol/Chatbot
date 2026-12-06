"""Fixture helpers for exact, owner-linked Memory source invalidation."""
from types import SimpleNamespace
from uuid import uuid4
import psycopg
from persona_agent.memory import admit_memory, amend_memory
from test_phase2_memory import actor, call, candidate, correction, turn


def link_memory(dsn,user,instance,conversation,turn_id):
    # Deliberately attach a record to the exact workflow evidence turn;
    # whole-turn invalidation must not depend on textual similarity.
    with psycopg.connect(dsn,autocommit=True) as conn:
        quote=conn.execute(
            """SELECT input_text FROM conversation_turns
               WHERE turn_id=%s AND user_id=%s AND instance_id=%s AND conversation_id=%s""",
            (turn_id,user,instance,conversation)).fetchone()[0]
    # Admission deduplicates by semantic slot, not by source turn. A
    # fixture-wide constant slot silently returns the first record when
    # several turns are linked in the same persona. Give each exact turn
    # its own slot, preserving repeat admission of the SAME turn.
    saved=call(dsn,admit_memory,actor(user),candidate(
        instance,conversation,SimpleNamespace(turn_id=turn_id),
        kind="FACT",predicate=f"workflow_evidence_{turn_id.hex}",value="reported",quote=quote,
    ))
    with psycopg.connect(dsn,autocommit=True) as conn:
        actual=conn.execute(
            """SELECT source_conversation_id,source_turn_id FROM memory_records
               WHERE memory_id=%s AND user_id=%s AND instance_id=%s""",
            (saved.memory_id,user,instance)).fetchone()
        assert actual==(conversation,turn_id), "fixture Memory linked to the wrong evidence turn"
    return saved


def invalidate(dsn,user,instance,saved,change="CORRECT"):
    if change=="EXPIRE":
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE memory_records SET expires_at=clock_timestamp()-interval '1 second' WHERE memory_id=%s",
                         (saved.memory_id,))
        return
    conv=uuid4()
    quote="Actually that earlier report was mistaken."
    newer=turn(dsn,user,instance,conv,quote)
    return call(dsn,amend_memory,actor(user),correction(
        instance,conv,newer,saved.memory_id,action=change,value="corrected",quote=quote,
    ))
