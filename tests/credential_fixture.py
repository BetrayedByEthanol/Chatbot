"""Explicit synthetic credential backend, never selectable from production env."""
from persona_agent.credential_backend import CredentialUnavailable


class MemoryCredentials:
    def __init__(self):
        self.items = {}

    def resolve(self, user_id, ref):
        try:
            return self.items[user_id, ref.credential_id]
        except KeyError:
            raise CredentialUnavailable("credential unavailable") from None

    def check(self, user_id, ref):
        return "AVAILABLE" if (user_id, ref.credential_id) in self.items else "MISSING"

    def store(self, user_id, ref, secret):
        key = (user_id, ref.credential_id)
        if key in self.items:
            return "EXISTS"
        self.items[key] = secret
        return "STORED"

    def delete(self, user_id, ref):
        key = (user_id, ref.credential_id)
        if key not in self.items:
            return "MISSING"
        del self.items[key]
        return "DELETED"


def provisioned_backend(user_id, ref, secret):
    backend = MemoryCredentials()
    backend.store(user_id, ref, secret)
    return backend
