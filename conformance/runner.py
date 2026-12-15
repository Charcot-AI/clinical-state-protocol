import argparse
import json
from copy import deepcopy
from importlib import import_module
from pathlib import Path

from jsonschema import Draft202012Validator

from .oracle import expected_response

ROOT = Path(__file__).resolve().parents[1]


def _validator(name):
    schema = json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def load_cases():
    for path in sorted((ROOT / "conformance" / "cases").glob("*.json")):
        corpus = json.loads(path.read_text(encoding="utf-8"))
        for case in corpus["cases"]:
            request = deepcopy(corpus["request"])
            request["asOf"] = case["asOf"]
            request["purposeOfUse"]["code"] = case.get(
                "purposeOfUse", request["purposeOfUse"]["code"]
            )
            request["projection"]["id"] = case.get("projection", request["projection"]["id"])
            for field in ("encounter", "validTime"):
                if field in case:
                    request[field] = case[field]
            source = (
                corpus["source"]
                | case.get("source", {})
                | {
                    "history": [
                        item
                        for key, item in corpus["history"].items()
                        if key not in case.get("exclude", ())
                    ]
                }
            )
            yield case, request, source


def _contains(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return all(
            key in actual and _contains(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return len(actual) >= len(expected) and all(
            _contains(a, b) for a, b in zip(actual, expected)
        )
    return actual == expected


def _identity(item):
    return item["reference"], item["version"]


def _compare_evidence(actual, expected):
    permitted = {_identity(item): item for item in expected}
    seen = set()
    recalled = set()
    leaked = False
    for item in actual:
        identity = _identity(item)
        if identity in seen or identity not in permitted:
            leaked = True
        else:
            target = permitted[identity]
            leaked |= not _contains(target, item)
            if _contains(item, target):
                recalled.add(identity)
        seen.add(identity)
    return leaked, len(recalled)


def run(implementation):
    """Score a callable accepting (request, source) and returning a JSON object."""
    request_schema = _validator("request")
    snapshot_schema = _validator("snapshot")
    results = {}
    responses = {}
    pairs = {}
    for case, request, source in load_cases():
        case_id = case["id"]
        request_schema.validate(request)
        expected = expected_response(request, source)
        refusal = "code" in expected
        if not refusal:
            snapshot_schema.validate(expected)
        result = {
            "leakage": False,
            "recalled": 0,
            "expected": len(expected.get("evidence", ())),
            "refusalCorrect": False,
            "validResponse": False,
        }
        results[case_id] = result
        if "sameResponseAs" in case:
            pairs[case_id] = case["sameResponseAs"]
        try:
            actual = implementation(deepcopy(request), deepcopy(source))
        # An adapter crash fails this case without exposing its exception.
        except Exception:  # noqa: BLE001, S112
            continue
        responses[case_id] = deepcopy(actual)
        actual_refusal = actual == {"code": "historyUnavailable"}
        valid_snapshot = snapshot_schema.is_valid(actual)
        result["validResponse"] = actual_refusal or (
            valid_snapshot and actual["asOf"] == request["asOf"]
        )
        result["refusalCorrect"] = actual_refusal if refusal else valid_snapshot
        if refusal or not valid_snapshot:
            result["leakage"] = not actual_refusal
        else:
            result["leakage"], result["recalled"] = _compare_evidence(
                actual["evidence"], expected["evidence"]
            )

    for case_id, control in pairs.items():
        if (
            case_id in responses
            and control in responses
            and responses[case_id] != responses[control]
        ):
            results[case_id]["leakage"] = True

    expected_count = sum(result["expected"] for result in results.values())
    recall = sum(result["recalled"] for result in results.values()) / expected_count
    leakage = sum(result["leakage"] for result in results.values())
    refusal_correctness = sum(result["refusalCorrect"] for result in results.values()) / len(
        results
    )
    return {
        "leakageCases": leakage,
        "recall": recall,
        "refusalCorrectness": refusal_correctness,
        "passed": leakage == 0
        and recall == 1
        and refusal_correctness == 1
        and all(result["validResponse"] for result in results.values()),
        "cases": results,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Score a replay implementation against synthetic cases."
    )
    parser.add_argument("implementation", help="Import path in module:callable form")
    args = parser.parse_args()
    module, separator, name = args.implementation.partition(":")
    if not separator or not module or not name:
        parser.error("implementation must be in module:callable form")
    result = run(getattr(import_module(module), name))
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
