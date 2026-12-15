"""Private, bounded SecretStorage helper; never invoke unlock or overwrite.

All inputs/outputs use inherited anonymous pipes. No CLI secret arguments,
disk staging, logging or provider traffic. Missing/locked stores fail closed.
"""
import json
import sys
from itertools import islice
from contextlib import closing
from uuid import UUID

from .credential_backend import attributes, valid_secret
from .model_registry_contracts import CredentialRef


def perform(service, request):
    action = request["action"]
    attrs = request["attributes"]
    if action not in ("resolve", "check", "store", "delete"):
        raise ValueError("invalid action")
    if set(request) != ({"action", "attributes", "secret"} if action == "store" else {"action", "attributes"}):
        raise ValueError("invalid request")
    if attrs != attributes(UUID(attrs["user_id"]), CredentialRef(credential_id=UUID(attrs["credential_id"]))):
        raise ValueError("invalid attributes")
    if action == "store" and not valid_secret(request["secret"]):
        raise ValueError("invalid secret")
    with closing(service.dbus_init()) as connection:
        # Search globally: a duplicate in any collection is an ambiguous
        # reference, not permission to choose or overwrite one of the items.
        items = list(islice(service.search_items(connection, attrs), 2))
        if len(items) > 1:
            return {"status": "CONFLICT"}
        if items:
            item = items[0]
            if item.get_attributes() != attrs:
                return {"status": "CONFLICT"}
            if item.is_locked():
                return {"status": "LOCKED"}
            if action == "store":
                return {"status": "EXISTS"}
            if action == "delete":
                item.delete()
                return {"status": "DELETED"}
            secret = item.get_secret().decode("ascii")
            if not valid_secret(secret):
                return {"status": "UNAVAILABLE"}
            return {"status": "AVAILABLE", **({"secret": secret} if action == "resolve" else {})}
        if action != "store":
            return {"status": "MISSING"}
        collection = service.Collection(connection)
        if collection.is_locked():
            return {"status": "LOCKED"}
        collection.create_item("Persona model credential", attrs, request["secret"].encode("ascii"),
                               replace=False)
        return {"status": "STORED"}


def main():
    action = None
    try:
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            raise ValueError("request exceeds bound")
        request = json.loads(raw)
        action = request.get("action")
        import secretstorage
        result = perform(secretstorage, request)
    except Exception:
        # Mutations may have reached the service before an error.
        result = {"status": "UNKNOWN" if action in ("store", "delete") else "UNAVAILABLE"}
    sys.stdout.write(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
