"""Finite public inference failure reasons. Never return exception text."""
from .conversation_contracts import ModelUnavailable


def public_model_failure(exc):
    if not isinstance(exc,ModelUnavailable):
        return None
    # Existing sanitized adapter messages and registry admission failures only.
    # An unrecognized exception stays the original generic MODEL_UNAVAILABLE.
    return {
        "model gateway request failed (timeout)":"TIMEOUT",
        "model gateway request failed (connection refused)":"CONNECTION_REFUSED",
        "model gateway request failed (connection reset)":"CONNECTION_RESET",
        "model gateway request failed (HTTP 404)":"MODEL_OR_ENDPOINT_NOT_FOUND",
        "model gateway request failed (HTTP 429)":"PROVIDER_RATE_LIMIT",
        "model gateway returned invalid response":"INVALID_PROVIDER_RESPONSE",
        "model gateway response exceeds size limit":"INVALID_PROVIDER_RESPONSE",
        "invalid structured model reply":"INVALID_PROVIDER_RESPONSE",
        "structured model reply must be an object":"INVALID_PROVIDER_RESPONSE",
        "structured model reply has no response text":"INVALID_PROVIDER_RESPONSE",
        "structured model reply is oversized":"INVALID_PROVIDER_RESPONSE",
        "model generation reached its limit":"GENERATION_LIMIT",
        "structured model generation reached its limit":"GENERATION_LIMIT",
        "registered model route unavailable":"ROUTE_UNAVAILABLE",
        "registered model budget unavailable":"BUDGET_UNAVAILABLE",
        "model credential unavailable":"CREDENTIAL_UNAVAILABLE",
    }.get(str(exc))
