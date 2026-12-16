"""Test oracle: expected responses for the closed synthetic model of the cases."""

from datetime import datetime

REFUSAL = {"code": "historyUnavailable"}


def _instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _bounds(valid_time):
    if isinstance(valid_time, dict):
        return _instant(valid_time["start"]), _instant(valid_time["end"])
    return _instant(valid_time), _instant(valid_time)


def _in_window(item, request):
    if "validTime" not in request:
        return True
    if "validTime" not in item:
        return False
    # The window is half-open: its start is included and its end is not.
    start, end = _bounds(request["validTime"])
    low, high = _bounds(item["validTime"])
    return start <= low < end if low == high else low < end and start <= high


def _covered(request, coverage, cutoff):
    return (
        _instant(coverage["cut"]) >= cutoff
        and coverage.get("subject", request.get("subject")) == request.get("subject")
        and ("types" not in coverage or set(request.get("types", [""])) <= set(coverage["types"]))
        and ("window" not in coverage or _spans(coverage["window"], request.get("validTime")))
    )


def _spans(covered, asked):
    if asked is None:
        return False
    (low, high), (start, end) = _bounds(covered), _bounds(asked)
    return low <= start < end <= high


def _ordered(history):
    """A history is usable when every version is dated and no two can be confused."""
    if not all("availableAt" in item for item in history):
        return False
    versions = [(item["reference"], item["version"]) for item in history]
    instants = [(item["reference"], _instant(item["availableAt"])) for item in history]
    return len(set(versions)) == len(history) == len(set(instants))


def expected_response(request, source):
    """Evaluate a case over readable item versions; permission is the source's job."""
    as_of = request.get("asOf", source.get("now"))
    cutoff, history = _instant(as_of), source["history"]
    if not _covered(request, source["coverage"], cutoff) or not _ordered(history):
        return dict(REFUSAL)

    latest = {}
    for item in sorted(history, key=lambda item: _instant(item["availableAt"])):
        if _instant(item["availableAt"]) <= cutoff:
            latest[item["reference"]] = item
    items = [
        item
        # The contract orders items by availability, then reference, then version.
        for item in sorted(
            latest.values(),
            key=lambda item: (_instant(item["availableAt"]), item["reference"], item["version"]),
        )
        if not item.get("withdrawn")
        and ("types" not in request or item.get("type") in request["types"])
        and all(
            key not in request or item.get(key) == request[key] for key in ("subject", "context")
        )
        and _in_window(item, request)
    ]
    snapshot = {"version": "0.2.0", "asOf": as_of, "items": items}
    if "profile" in source:
        snapshot["profile"] = source["profile"]
    return snapshot
