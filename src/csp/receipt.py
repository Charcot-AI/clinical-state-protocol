"""Digests that tie a Snapshot to the bytes that were delivered, and a Turn to its input."""

import json
from copy import deepcopy
from hashlib import sha256

from csp.core import VERSION, current_instant, instant, present

CANONICALIZATION = "csp-jcs-v1"
_HASHED = ("content", "attachments")
# The source assigns these when it saves an output, so an output cannot carry them.
_ASSIGNED = ("reference", "version", "availableAt")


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
        # Zero bytes delivered is still a delivery.
        "bytesDigest": None if delivered_bytes is None else sha256(delivered_bytes).hexdigest(),
        "items": [
            {
                "reference": item["reference"],
                "version": item["version"],
                # The files of a version are part of what was shown.
                "digest": item_digest(item),
                # Only an assumed time is stated: it limits what the Receipt can show.
                **({"availability": "assumed"} if item.get("availability") == "assumed" else {}),
            }
            for item in snapshot["items"]
        ],
        "delivery": delivery,
    }
    # An undeclared member is left out.
    return present(receipt)


def turn_digest(turn_json: str | bytes) -> str:
    """Hash the original Turn JSON: SHA-256 of its csp-jcs-v1 form, extra members included."""
    return sha256(canonicalize(turn_json)).hexdigest()


def turn(receipts, output, *, read=None, producer=None, now=None):
    """Return the Turn that links the Snapshots received to the items produced, and its digest."""
    # `read` holds, for each receipt, the digests of the attachments actually read.
    read = [()] * len(receipts) if read is None else read
    if len(read) != len(receipts):
        raise ValueError("Expected one list of read digests per receipt")
    # A copy: the source adds identity to the items it saves, and the Turn must not change.
    output = deepcopy(list(output))
    if any(key in item for item in output for key in _ASSIGNED):
        raise ValueError("An output item has no reference, version or availableAt")
    # `now` is when the output was produced, by default the current instant.
    produced_at = now or current_instant()
    # The same rule as every other instant: seconds and a timezone.
    instant(produced_at)
    record = {
        "version": VERSION,
        "input": [_received(receipt, digests) for receipt, digests in zip(receipts, read)],
        "output": output,
        "producer": producer,
        "producedAt": produced_at,
    }
    record = present(record)
    return record, turn_digest(json.dumps(record))


def _received(receipt, digests):
    entry = {key: receipt[key] for key in ("snapshotDigest", "bytesDigest") if key in receipt}
    if "snapshotDigest" not in entry:
        raise ValueError("A receipt names its snapshot by digest")
    if digests:
        # A set in a fixed order: reading the same files gives the same Turn digest.
        entry["attachments"] = sorted(set(digests))
    return entry
