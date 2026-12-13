"""Checkpoint v2 is versioned, bounded, and never an authorization token."""
from uuid import uuid4
import pytest
from pydantic import ValidationError

from persona_agent.memory_restore_contracts import MemoryRestoreCheckpoint,RESTORE_SURFACES,checkpoint_digest
from persona_agent.memory_post_restore_contracts import (
    PostActivationRestoreCheckpoint,POST_RESTORE_SURFACES,post_checkpoint_digest)
from persona_agent.restore_startup import external_startup_blockers,require_service_startup,RestoreStartupBlocked


def baseline():
    return dict(user_id=uuid4(),instance_id=uuid4(),historical_revision=1,
        pins=[dict(surface=s,count=0,metadata_sha256="0"*64) for s in POST_RESTORE_SURFACES])


def test_post_checkpoint_version_scope_and_complete_order():
    fields=baseline()
    cp=PostActivationRestoreCheckpoint(**fields)
    assert len(cp.pins)==13
    assert PostActivationRestoreCheckpoint.model_validate_json(cp.model_dump_json())==cp
    assert post_checkpoint_digest(cp)!=post_checkpoint_digest(cp.model_copy(update={"user_id":uuid4()}))
    old=MemoryRestoreCheckpoint(**{**fields,"pins":fields["pins"][:len(RESTORE_SURFACES)]})
    assert checkpoint_digest(old)!=post_checkpoint_digest(cp)
    for extra in ({"contract_version":1},{"contract_version":2.0},{"contract_version":True},
                  {"pins":fields["pins"][:-1]},{"pins":list(reversed(fields["pins"]))},
                  {"pins":[{**fields["pins"][0],"count":257},*fields["pins"][1:]]},
                  {"historical_revision":True},{"startup_authorized":True},{"payload":"secret"}):
        with pytest.raises(ValidationError):
            PostActivationRestoreCheckpoint(**{**fields,**extra})


def test_external_hold_blocks_before_database_access():
    assert external_startup_blockers({})==[]
    assert external_startup_blockers({"PERSONA_RESTORE_QUARANTINE":"0"})==[]
    assert external_startup_blockers({"PERSONA_RESTORE_QUARANTINE":"1"})==["RESTORE_QUARANTINE_ACTIVE"]
    assert external_startup_blockers({"PERSONA_RESTORE_QUARANTINE":"true"})==[
        "RESTORE_QUARANTINE_CONFIGURATION_INVALID"]
    # This call must reject before importing psycopg or opening a connection.
    with pytest.raises(RestoreStartupBlocked):
        require_service_startup("not-a-real-dsn",env={"PERSONA_RESTORE_QUARANTINE":"1"})
