import re
import time
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pydantic import AnyHttpUrl, ValidationError

from mcp.server.auth.provider import AccessToken, TokenVerifier

_SMART_SCOPE = re.compile(r"^(?:patient|user|system)/(\*|[A-Z][A-Za-z]+)\.(read|[cruds]+)$")


def audience_matches(token_resource: str | None, expected_resource: str) -> bool:
    """Compare RFC 8707 resource indicators as normalized HTTP(S) URLs."""
    try:
        actual = str(AnyHttpUrl(token_resource or ""))
        expected = str(AnyHttpUrl(expected_resource))
    except ValidationError:
        return False
    return actual.removesuffix("/") == expected.removesuffix("/")


def validate_access_token(
    token: AccessToken | None,
    *,
    resource_server_url: str,
) -> AccessToken | None:
    """Enforce token presence, expiry, and RFC 8707 audience binding."""
    if token is None:
        return None
    if token.expires_at is not None and token.expires_at < int(time.time()):
        return None
    if not audience_matches(token.resource, resource_server_url):
        return None
    return token


class StaticTokenVerifier(TokenVerifier):
    """In-memory TokenVerifier for synthetic bearer tokens in tests."""

    def __init__(self, tokens: Mapping[str, AccessToken]) -> None:
        self._tokens = dict(tokens)

    async def verify_token(self, token: str) -> AccessToken | None:
        access_token = self._tokens.get(token)
        if access_token is None:
            return None
        if access_token.expires_at is not None and access_token.expires_at < int(time.time()):
            return None
        return access_token


def _read_scopes(scopes: Sequence[str]) -> tuple[bool, set[str]]:
    wildcard = False
    allowed: set[str] = set()
    for scope in scopes:
        match = _SMART_SCOPE.fullmatch(scope)
        if not match:
            continue
        resource_type, perms = match.groups()
        # Only read/search permissions authorize replay reads.
        if perms != "read" and "r" not in perms and "s" not in perms:
            continue
        if resource_type == "*":
            wildcard = True
        else:
            allowed.add(resource_type)
    return wildcard, allowed


def _security_labels_allowed(resource: Mapping[str, Any], allowed_labels: set[str]) -> bool:
    labels = resource.get("meta", {}).get("security")
    if not labels:
        return True
    if not isinstance(labels, list):
        return False
    for label in labels:
        if not isinstance(label, Mapping):
            return False
        code = label.get("code")
        if not isinstance(code, str) or not code or code not in allowed_labels:
            return False
    return True


def authorize_resources(
    resources: Sequence[dict[str, Any]],
    *,
    request: Mapping[str, Any],
    token: AccessToken,
    historical_scopes_by_purpose: Mapping[str, Collection[str]] | None = None,
) -> list[dict[str, Any]]:
    """Filter resources to the intersection of historical policy and current token access.

    Excluded items are omitted silently without revealing existence or counts.
    """
    claims = token.claims or {}
    purpose_code = request["purposeOfUse"]["code"]
    if "purposes" in claims and purpose_code not in claims["purposes"]:
        return []
    bound_patient = claims.get("patient")
    if bound_patient is not None and bound_patient != request["patient"]:
        return []

    wildcard, current_types = _read_scopes(token.scopes)
    if not wildcard and not current_types:
        return []

    historical_types: set[str] | None = None
    if historical_scopes_by_purpose is not None:
        historical_types = set(historical_scopes_by_purpose.get(purpose_code, ()))
        if not historical_types:
            return []

    allowed_labels = set(claims.get("allowed_security_labels", ()))
    authorized: list[dict[str, Any]] = []
    for resource in resources:
        resource_type = resource.get("resourceType")
        if not isinstance(resource_type, str):
            continue
        if not wildcard and resource_type not in current_types:
            continue
        if historical_types is not None and resource_type not in historical_types:
            continue
        if (
            bound_patient is not None
            and resource.get("subject", {}).get("reference") != bound_patient
        ):
            continue
        if not _security_labels_allowed(resource, allowed_labels):
            continue
        authorized.append(resource)
    return authorized
