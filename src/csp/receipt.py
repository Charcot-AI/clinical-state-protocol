"""Digests that tie a Snapshot to the bytes that were delivered."""

import json
from hashlib import sha256

from csp.core import VERSION

CANONICALIZATION = "csp-jcs-v1"
_HASHED = ("content", "attachments")


class _Number(str):
    pass


def _unique_object(members):
    result = dict(members)
    if len(result) != len(members):
        raise ValueError("Duplicate JSON object member")
    return result


def _reject_constant(_):
    raise ValueError("Non-finite JSON number")


def _serialize(value):
    if isinstance(value, _Number):
        if any(marker in value for marker in ".eE"):
            return value
        integer = int(value)
        if abs(integer) > 2**53 - 1:
            raise ValueError("Integer outside the interoperable JSON range")
        return str(integer)
    if isinstance(value, dict):
        keys = sorted(value, key=lambda key: key.encode("utf-16-be"))
        members = (f"{_serialize(key)}:{_serialize(value[key])}" for key in keys)
        return "{" + ",".join(members) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(_serialize, value)) + "]"
    return json.dumps(value, ensure_ascii=False)


def _parse_json(snapshot_json):
    if not isinstance(snapshot_json, (str, bytes)):
        raise TypeError("Expected original Snapshot JSON text or bytes")
    if isinstance(snapshot_json, bytes):
        snapshot_json = snapshot_json.decode("utf-8")
    # Numbers stay as written, so 2.00 and 2 hash differently.
    return json.loads(
        snapshot_json,
        parse_int=_Number,
        parse_float=_Number,
        parse_constant=_reject_constant,
        object_pairs_hook=_unique_object,
    )


def _digest(value):
    return sha256(_serialize(value).encode("utf-8")).hexdigest()


def item_digest(item):
    """Hash what one version shows: its content and its files."""
    return _digest({key: item[key] for key in _HASHED if key in item})


def canonicalize(snapshot_json: str | bytes) -> bytes:
    """Apply csp-jcs-v1: RFC 8785, with fractions and exponents emitted as written."""
    return _serialize(_parse_json(snapshot_json)).encode("utf-8")


def build_receipt(
    snapshot_json: str | bytes,
    delivered_bytes: bytes | None = None,
    *,
    coverage: dict | None = None,
    policy: dict | None = None,
    projection: dict | None = None,
    delivery: dict | None = None,
) -> dict:
    """Build a Receipt from the original Snapshot JSON and what the source declared."""
    snapshot = _parse_json(snapshot_json)
    if snapshot["version"] != VERSION:
        raise ValueError("Unsupported Snapshot version")
    receipt = {
        "version": VERSION,
        "asOf": snapshot["asOf"],
        "policy": policy,
        "projection": projection,
        "coverage": coverage,
        "canonicalization": CANONICALIZATION,
        "snapshotDigest": _digest(snapshot),
        "bytesDigest": delivered_bytes and sha256(delivered_bytes).hexdigest(),
        "items": [
            {
                "reference": item["reference"],
                "version": item["version"],
                # The files of a version are part of what was shown.
                "digest": item_digest(item),
            }
            for item in snapshot["items"]
        ],
        "delivery": delivery,
    }
    # A receipt states only what exists: an undeclared member is left out.
    return {key: value for key, value in receipt.items() if value is not None}
