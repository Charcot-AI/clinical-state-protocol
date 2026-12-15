from datetime import datetime


def _instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _in_encounter(resource, request):
    if "encounter" not in request:
        return True
    return resource.get("encounter", {}).get("reference") == request["encounter"]


def _in_window(item, request):
    # The window is half-open: its start is included and its end is not.
    if "validTime" not in request:
        return True
    window = request["validTime"]
    return _instant(window["start"]) <= _instant(item["validTime"]) < _instant(window["end"])


def expected_response(request, source):
    """Evaluate the closed synthetic fixture model, not a live FHIR source."""
    if not source["historyComplete"]:
        return {"code": "historyUnavailable"}

    cutoff = _instant(request["asOf"])
    latest = {}
    for item in source["history"]:
        current = latest.get(item["reference"])
        if _instant(item["availableAt"]) <= cutoff and (
            current is None or _instant(current["availableAt"]) < _instant(item["availableAt"])
        ):
            latest[item["reference"]] = item
    purpose = request["purposeOfUse"]["code"]
    allowed = set(source["historicalScopeByPurpose"].get(purpose, ())) & set(source["currentScope"])
    fields = source["projections"][request["projection"]["id"]]
    evidence = []
    # The contract orders evidence by availability, then reference, then version.
    for item in sorted(
        latest.values(),
        key=lambda item: (_instant(item["availableAt"]), item["reference"], item["version"]),
    ):
        resource = item["resource"]
        if (
            resource["resourceType"] in allowed
            and resource["subject"]["reference"] == request["patient"]
            and resource["status"] != "entered-in-error"
            and _in_encounter(resource, request)
            and _in_window(item, request)
        ):
            evidence.append(
                {**item, "resource": {key: resource[key] for key in fields if key in resource}}
            )

    return {"version": request["version"], "asOf": request["asOf"], "evidence": evidence}
