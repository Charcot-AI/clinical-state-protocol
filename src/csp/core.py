"""As-of selection over item versions. The core reads the envelope, never the content."""

import re
from datetime import datetime, timezone
from hashlib import sha256

VERSION = "0.2.0"

_INSTANT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(\.[0-9]{1,6})?(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
    re.IGNORECASE,
)
_REQUEST = {
    "version",
    "asOf",
    "subject",
    "context",
    "types",
    "validTime",
    "purpose",
    "projection",
}


class HistoryUnavailable(ValueError):
    """The source cannot show that its history answers this request."""

    code = "historyUnavailable"


class NotFound(LookupError):
    """No file with this digest can be read through this request."""

    code = "notFound"


def instant(value):
    """Parse a timestamp that has seconds and a timezone."""
    if not isinstance(value, str) or not _INSTANT.fullmatch(value):
        raise ValueError("Expected a timestamp with seconds and a timezone")
    return datetime.fromisoformat(value[:-1] + "+00:00" if value[-1] in "Zz" else value)


def current_instant():
    """Return the current instant, in the form the protocol writes."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def present(members):
    """Drop the members that are None: an object states only what exists."""
    return {key: value for key, value in members.items() if value is not None}


def _window(value):
    start, end = instant(value["start"]), instant(value["end"])
    if start >= end:
        raise ValueError("Expected a nonempty time window")
    return start, end


def _overlaps(valid_time, window):
    # The window is half-open: its start is included and its end is not.
    start, end = window
    try:
        if isinstance(valid_time, str):
            return start <= instant(valid_time) < end
        return instant(valid_time["start"]) < end and start <= instant(valid_time["end"])
    # Without a comparable valid time the item cannot be placed in the window.
    except (KeyError, TypeError, ValueError):
        return False


def check_coverage(request, coverage):
    """Refuse unless the declared coverage reaches the cutoff and spans the request."""
    try:
        if instant(coverage["cut"]) < instant(request["asOf"]):
            raise ValueError
        # An optional member limits the declaration, so the request must stay inside it.
        if "subject" in coverage and coverage["subject"] != request["subject"]:
            raise ValueError
        if "types" in coverage and not set(request["types"]) <= set(coverage["types"]):
            raise ValueError
        if "window" in coverage:
            covered, asked = _window(coverage["window"]), _window(request["validTime"])
            if not covered[0] <= asked[0] < asked[1] <= covered[1]:
                raise ValueError
    except (KeyError, TypeError, ValueError):
        raise HistoryUnavailable("The source coverage does not span this request") from None


def _latest(versions, cutoff):
    """Pick, for each reference, the version most recently available at the cutoff."""
    latest, seen = {}, set()
    for item in versions:
        try:
            reference, version = item["reference"], item["version"]
            if not all(isinstance(label, str) and label for label in (reference, version)):
                raise ValueError
            available = instant(item["availableAt"])
        except (KeyError, TypeError, ValueError):
            raise HistoryUnavailable("A version is missing its identity or availability") from None
        # A repeated version or two versions at one instant leave the order unknown.
        if (reference, version) in seen:
            raise HistoryUnavailable("The history repeats a version")
        seen.add((reference, version))
        if (reference, available) in seen:
            raise HistoryUnavailable("The history does not establish version order")
        seen.add((reference, available))
        if available > cutoff:
            continue
        if reference not in latest or available > latest[reference][0]:
            latest[reference] = (available, item)
    return latest.values()


def at_cutoff(request, now=None):
    """Return the request with its cutoff; without one, the question is what can be read now."""
    if not set(request) <= _REQUEST:
        raise ValueError("Unknown request member")
    if request.get("version", VERSION) != VERSION:
        raise ValueError("Unsupported protocol version")
    # The source compares the purpose, so it must get a string it can compare.
    if "purpose" in request and not (isinstance(request["purpose"], str) and request["purpose"]):
        raise ValueError("Expected a nonempty purpose")
    return {"asOf": now or current_instant(), **request}


def select(request, versions, coverage):
    """Return the Snapshot of the item versions readable at the request cutoff."""
    as_of = request["asOf"]
    cutoff = instant(as_of)
    window = _window(request["validTime"]) if "validTime" in request else None
    check_coverage(request, coverage)

    items = []
    # The contract orders items by availability, then reference, then version.
    for _, item in sorted(
        _latest(versions, cutoff), key=lambda e: (e[0], e[1]["reference"], e[1]["version"])
    ):
        if item.get("withdrawn"):
            continue
        if "types" in request and item.get("type") not in request["types"]:
            continue
        if any(key in request and item.get(key) != request[key] for key in ("subject", "context")):
            continue
        if window is not None and not _overlaps(item.get("validTime"), window):
            continue
        items.append(item)
    return {"version": VERSION, "asOf": as_of, "items": items}


def attachment(snapshot, source, digest):
    """Return the descriptor and the bytes of a file that the Snapshot lists."""
    listed = (file for item in snapshot["items"] for file in item.get("attachments", ()))
    descriptor = next((file for file in listed if file.get("digest") == digest), None)
    try:
        if descriptor is None:
            raise LookupError
        data = source.open(digest)
        # Bytes that differ from the descriptor are not the file that was listed.
        if sha256(data).hexdigest() != digest or len(data) != descriptor["size"]:
            raise LookupError
    # Every cause gets the same refusal, so it cannot reveal that a file exists.
    except (AttributeError, LookupError, TypeError):  # no `open`, no file, or no bytes
        raise NotFound("No readable file has this digest") from None
    return descriptor, data
