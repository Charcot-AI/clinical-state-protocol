"""A second resolver for the protocol, written apart from the `csp` package.

It shares no code with the reference core, so agreement between the two on the
conformance cases is evidence about the contract and not about one codebase.
"""

import hashlib
from base64 import b64decode
from datetime import datetime
from itertools import pairwise

REFUSAL = {"code": "historyUnavailable"}
NOT_FOUND = {"code": "notFound"}


class _Refuse(Exception):
    pass


def _time(text):
    if not isinstance(text, str) or "T" not in text:
        raise _Refuse
    try:
        moment = datetime.fromisoformat(text.upper().replace("Z", "+00:00"))
    except ValueError:
        raise _Refuse from None
    if moment.tzinfo is None:
        raise _Refuse
    return moment


def _span(value):
    # An instant is a span of zero length.
    if isinstance(value, dict):
        return _time(value["start"]), _time(value["end"])
    return _time(value), _time(value)


def _within_coverage(request, coverage, cutoff):
    if _time(coverage["cut"]) < cutoff:
        return False
    if "subject" in coverage and request.get("subject") != coverage["subject"]:
        return False
    if "types" in coverage and not set(request.get("types") or [None]) <= set(coverage["types"]):
        return False
    if "window" in coverage:
        if "validTime" not in request:
            return False
        (low, high), (start, end) = _span(coverage["window"]), _span(request["validTime"])
        return low <= start < end <= high
    return True


def _timeline(history):
    """Order every version by reference and availability, refusing an unclear order."""
    rows = []
    for entry in history:
        if not entry.get("reference") or not entry.get("version"):
            raise _Refuse
        rows.append((entry["reference"], _time(entry.get("availableAt")), entry))
    rows.sort(key=lambda row: row[:2])
    for (ref_a, at_a, _), (ref_b, at_b, _) in pairwise(rows):
        if ref_a == ref_b and at_a == at_b:
            raise _Refuse
    return rows


def _matches(entry, request):
    if entry.get("withdrawn"):
        return False
    if "types" in request and entry.get("type") not in request["types"]:
        return False
    for name in ("subject", "context"):
        if name in request and entry.get(name) != request[name]:
            return False
    if "validTime" in request:
        if "validTime" not in entry:
            return False
        (start, end), (low, high) = _span(request["validTime"]), _span(entry["validTime"])
        # The request window includes its start and excludes its end.
        return low < end and start <= high if low != high else start <= low < end
    return True


def replay(request, source):
    """Answer a Request over a synthetic source, as a Snapshot or the refusal."""
    try:
        as_of = request.get("asOf") or source["now"]
        cutoff = _time(as_of)
        if not _within_coverage(request, source["coverage"], cutoff):
            return dict(REFUSAL)
        current = {}
        versions = set()
        for reference, available, entry in _timeline(source["history"]):
            if (reference, entry["version"]) in versions:
                raise _Refuse
            versions.add((reference, entry["version"]))
            # Rows arrive oldest first, so the last one at or before the cutoff wins.
            if available <= cutoff:
                current[reference] = (available, reference, entry["version"], entry)
    except (_Refuse, KeyError, TypeError):
        return dict(REFUSAL)

    snapshot = {
        "version": "0.2.0",
        "asOf": as_of,
        "items": [row[3] for row in sorted(current.values(), key=lambda r: r[:3])],
    }
    snapshot["items"] = [entry for entry in snapshot["items"] if _matches(entry, request)]
    if "profile" in source:
        snapshot["profile"] = source["profile"]
    return snapshot


def fetch(request, source, digest):
    """Answer a read over a synthetic source, as the bytes of a file or a refusal."""
    snapshot = replay(request, source)
    if "items" not in snapshot:
        return snapshot
    # Only a file that the answer to this very request lists may leave the source.
    listed = any(
        entry.get("digest") == digest
        for item in snapshot["items"]
        for entry in item.get("attachments", [])
    )
    stored = source.get("files", {}).get(digest) if listed else None
    data = b64decode(stored) if isinstance(stored, str) else None
    if data is None or hashlib.sha256(data).hexdigest() != digest:
        return dict(NOT_FOUND)
    return data
