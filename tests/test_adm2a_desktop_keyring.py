"""Opt-in desktop smoke: actual Secret Service across persistent resolver processes.

Only generated synthetic keys and unique references. No provider request, DB,
credential discovery, wallet unlock, production credentials or network fallback.
Run explicitly in an unlocked development login session.
"""
import json
import os
import select
import subprocess
import sys
from uuid import uuid4

import pytest

from persona_agent.credential_backend import configured_backend
from persona_agent.local_runtime import service_environment
from persona_agent.model_registry_contracts import CredentialRef

pytestmark = pytest.mark.skipif(os.environ.get("P35_ADM2A_KEYRING_TEST") != "1",
    reason="explicit development desktop Secret Service acceptance required")

CHILD = '''
import hmac
import json
import sys
from uuid import UUID
from persona_agent.model_registry_contracts import CredentialRef
from persona_agent.registered_model_gateway import resolve_credential
from persona_agent.conversation_contracts import ModelUnavailable
for line in sys.stdin:
    try:
        cmd=json.loads(line)
        try:
            actual=resolve_credential(UUID(cmd["user_id"]), CredentialRef(credential_id=UUID(cmd["reference"])))
        except ModelUnavailable:
            ok=cmd["expected"] is None
        else:
            ok=cmd["expected"] is not None and hmac.compare_digest(actual,cmd["expected"])
        print("OK" if ok else "FAIL",flush=True)
    except Exception:
        print("FAIL",flush=True)
'''


def test_desktop_keyring_hot_resolution_across_existing_processes():
    assert os.environ.get("PERSONA_CREDENTIAL_BACKEND") == "secret-service"
    backend = configured_backend()
    uid = uuid4()
    other = uuid4()
    first, second = (CredentialRef(credential_id=uuid4()) for _ in range(2))
    one, two = ("synthetic-adm2a-" + uuid4().hex for _ in range(2))
    workers = []

    def observe(user, ref, expected):
        for worker in workers:
            worker.stdin.write(json.dumps({"user_id": str(user), "reference": str(ref.credential_id),
                "expected": expected}) + "\n")
            worker.stdin.flush()
            assert select.select([worker.stdout], [], [], 12)[0], "resolver response timed out"
            assert worker.stdout.readline().strip() == "OK", "unexpected resolver result"

    try:
        for _ in range(2):
            workers.append(subprocess.Popen([sys.executable, "-c", CHILD], text=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=service_environment(os.environ), close_fds=True))
        observe(uid, first, None)
        assert backend.store(uid, first, one) == "STORED"
        observe(uid, first, one)
        observe(other, first, None)
        assert backend.store(uid, second, two) == "STORED"
        observe(uid, second, two)
        assert backend.delete(uid, first) == "DELETED"
        observe(uid, first, None)
        observe(uid, second, two)
        assert backend.delete(uid, second) == "DELETED"
        observe(uid, second, None)
    finally:
        try:
            for ref in (first, second):
                assert backend.delete(uid, ref) in ("DELETED", "MISSING"), "synthetic keyring cleanup required"
        finally:
            for worker in workers:
                worker.stdin.close()
                try:
                    worker.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait(timeout=3)
                worker.stdout.close()
