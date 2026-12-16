"""Clinical State Protocol: what a caller could read at a decision time."""

import json

from csp.core import HistoryUnavailable, at_cutoff, select
from csp.receipt import build_receipt, turn
from csp.source import Source
from csp.tree import text, tree

__all__ = ["HistoryUnavailable", "Source", "query", "text", "tree", "turn"]

_DECLARED = ("coverage", "policy", "projection")


def query(request, source, *, now=None, delivery=None):
    """Return the Snapshot at the request cutoff and the Receipt that describes it.

    The source hands over only what the caller may read, already projected, and
    declares its history coverage and the rules it applied. Permission is its job.
    Without `asOf` the cutoff is `now`, by default the current instant. A transport
    passes `delivery` to record the payload it sends.
    """
    # The cutoff is fixed before the source is read, so the source answers for that instant.
    request = at_cutoff(request, now)
    versions, declaration = source.history(request)
    snapshot = select(request, versions, declaration.get("coverage"))
    if "profile" in declaration:
        snapshot["profile"] = declaration["profile"]
    payload = json.dumps(snapshot, separators=(",", ":")).encode("utf-8")
    receipt = build_receipt(
        payload,
        payload if delivery else None,
        delivery=delivery,
        **{key: declaration[key] for key in _DECLARED if key in declaration},
    )
    return snapshot, receipt
