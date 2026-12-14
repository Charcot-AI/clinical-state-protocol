import json
from hashlib import sha256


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


def canonicalize_evidence(snapshot_json: str | bytes) -> bytes:
    """Apply fhir-jcs-v1: emit fractions and exponents verbatim, otherwise use RFC 8785."""
    if not isinstance(snapshot_json, (str, bytes)):
        raise TypeError("Expected original Snapshot JSON text or bytes")
    if isinstance(snapshot_json, bytes):
        snapshot_json = snapshot_json.decode("utf-8")
    parsed = json.loads(
        snapshot_json,
        parse_int=_Number,
        parse_float=_Number,
        parse_constant=_reject_constant,
        object_pairs_hook=_unique_object,
    )
    return _serialize(parsed).encode("utf-8")


def build_receipt(
    snapshot_json: str | bytes,
    delivered_bytes: bytes,
    *,
    policy: dict,
    projection: dict,
    coverage: dict,
    delivery: dict,
) -> dict:
    """Build a Receipt from the original pre-truncation Snapshot JSON and delivered bytes."""
    canonical = canonicalize_evidence(snapshot_json)
    # Artifact digests hash compact resource JSON in its original member order.
    snapshot = json.loads(snapshot_json)
    if snapshot["version"] != "0.1.0":
        raise ValueError("Unsupported Snapshot version")
    return {
        "version": snapshot["version"],
        "asOf": snapshot["asOf"],
        "policy": policy,
        "projection": projection,
        "coverage": coverage,
        "canonicalization": "fhir-jcs-v1",
        "evidenceDigest": sha256(canonical).hexdigest(),
        "bytesDigest": sha256(delivered_bytes).hexdigest(),
        "artifacts": [
            {
                "reference": item["reference"],
                "version": item["version"],
                "digest": sha256(
                    json.dumps(item["resource"], separators=(",", ":")).encode("utf-8")
                ).hexdigest(),
            }
            for item in snapshot["evidence"]
        ],
        "delivery": delivery,
    }
