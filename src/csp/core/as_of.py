import re
from datetime import datetime


class HistoryUnavailable(ValueError):
    code = "historyUnavailable"


_INSTANT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(\.[0-9]{1,6})?(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
    re.IGNORECASE,
)


def _instant(value):
    if not isinstance(value, str) or not _INSTANT.fullmatch(value):
        raise ValueError("Expected a timestamp with seconds and a timezone")
    return datetime.fromisoformat(value[:-1] + "+00:00" if value[-1] in "Zz" else value)


def _window(value):
    start, end = _instant(value["start"]), _instant(value["end"])
    if start >= end:
        raise ValueError("Expected a nonempty time window")
    return start, end


def _check_coverage(request, coverage, cutoff, window, resource_types):
    try:
        labels = (coverage[field] for field in ("manifestVersion", "source", "channel"))
        if not all(isinstance(label, str) and label for label in labels):
            raise ValueError
        if coverage["patient"] != request["patient"] or _instant(coverage["cut"]) < cutoff:
            raise ValueError
        if "resourceTypes" in coverage and (
            resource_types is None or not resource_types <= set(coverage["resourceTypes"])
        ):
            raise ValueError
        if "window" in coverage:
            start, end = _window(coverage["window"])
            if window is None or not start <= window[0] < window[1] <= end:
                raise ValueError
    except (KeyError, TypeError, ValueError):
        raise HistoryUnavailable("The source manifest does not cover this request") from None


def _available_at(resource):
    try:
        meta = resource["meta"]
        version = meta["versionId"]
        if not isinstance(version, str) or not version:
            raise ValueError
        updated = meta["lastUpdated"]
        stored_at = _instant(updated)
        if (
            resource["resourceType"] == "Observation"
            and resource.get("status") != "entered-in-error"
        ):
            issued = resource["issued"]
            released_at = _instant(issued)
            if released_at > stored_at:
                return released_at, issued, version
        return stored_at, updated, version
    except (KeyError, TypeError, ValueError):
        raise HistoryUnavailable("A version is missing availability evidence") from None


def _valid_time(resource):
    for field in ("effectiveDateTime", "effectiveInstant", "occurrenceDateTime"):
        if field in resource:
            value = resource[field]
            return value, (_instant(value),)
    for field in ("effectivePeriod", "occurrencePeriod"):
        if field in resource:
            period = resource[field]
            value = {key: period[key] for key in ("start", "end")}
            start, end = _instant(value["start"]), _instant(value["end"])
            if start > end:
                raise ValueError("Expected an ordered clinical period")
            return value, (start, end)
    return None, ()


def query(request, resources, *, coverage=None):
    """Resolve a validated Request over an authorized, projected synthetic history.

    The trusted source manifest certifies complete version and release history for
    its patient and channel through cut. Optional resourceTypes and window limit
    what it certifies, not which versions the source must retain.
    Observation results require issued as channel release evidence. Other
    versions, including retractions, are exposed at lastUpdated.
    """
    if not request.get("purposeOfUse") or not request.get("projection"):
        raise ValueError("A request requires purposeOfUse and projection")
    cutoff = _instant(request["asOf"])
    window = _window(request["validTime"]) if "validTime" in request else None
    types = request.get("filters", {}).get("resourceTypes")
    resource_types = set(types) if types is not None else None
    _check_coverage(request, coverage, cutoff, window, resource_types)

    visible = {}
    seen_versions = set()
    seen_instants = set()
    for resource in resources:
        resource_type = resource["resourceType"]
        if resource_types is not None and resource_type not in resource_types:
            continue
        reference = f"{resource_type}/{resource['id']}"
        instant, available_at, version = _available_at(resource)
        if (reference, version) in seen_versions:
            raise HistoryUnavailable("The history repeats a version")
        seen_versions.add((reference, version))
        if instant > cutoff:
            continue
        if (reference, instant) in seen_instants:
            raise HistoryUnavailable("The history does not establish version order")
        seen_instants.add((reference, instant))
        previous = visible.get(reference)
        if previous is None or instant > previous[0]:
            visible[reference] = (instant, available_at, version, resource)

    evidence = []
    # The contract orders evidence by availability, then reference, then version.
    ordered = sorted(visible.items(), key=lambda entry: (entry[1][0], entry[0], entry[1][2]))
    for reference, (_, available_at, version, resource) in ordered:
        if resource.get("subject", {}).get("reference") != request["patient"]:
            continue
        if "encounter" in request and (
            resource.get("encounter", {}).get("reference") != request["encounter"]
        ):
            continue
        if resource.get("status") == "entered-in-error":
            continue
        try:
            valid_time, bounds = _valid_time(resource)
        except (KeyError, TypeError, ValueError):
            valid_time, bounds = None, ()
        if window is not None:
            if not bounds:
                raise HistoryUnavailable("A version is missing comparable clinical time")
            start, end = window
            if len(bounds) == 1:
                overlaps = start <= bounds[0] < end
            else:
                overlaps = bounds[0] < end and start <= bounds[1]
            if not overlaps:
                continue
        item = {
            "reference": reference,
            "version": version,
            "availableAt": available_at,
            "resource": resource,
        }
        if valid_time is not None:
            item["validTime"] = valid_time
        evidence.append(item)
    return {"version": request["version"], "asOf": request["asOf"], "evidence": evidence}
