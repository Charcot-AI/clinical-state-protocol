from datetime import datetime


def _instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def expected_response(request, source):
    """Evaluate the closed synthetic fixture model, not a live FHIR source."""
    if not source["historyComplete"]:
        return {"code": "historyUnavailable"}

    cutoff = _instant(request["asOf"])
    eligible = [item for item in source["history"] if _instant(item["availableAt"]) <= cutoff]
    latest = {
        item["reference"]: item
        for item in sorted(eligible, key=lambda item: _instant(item["availableAt"]))
    }
    purpose = request["purposeOfUse"]["code"]
    allowed = set(source["historicalScopeByPurpose"].get(purpose, ())) & set(source["currentScope"])
    fields = source["projections"][request["projection"]["id"]]
    evidence = []
    for item in latest.values():
        resource = item["resource"]
        if (
            resource["resourceType"] in allowed
            and resource["subject"]["reference"] == request["patient"]
            and resource["status"] != "entered-in-error"
        ):
            evidence.append(
                {**item, "resource": {key: resource[key] for key in fields if key in resource}}
            )

    return {"version": request["version"], "asOf": request["asOf"], "evidence": evidence}
