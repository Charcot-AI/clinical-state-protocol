import json
from hashlib import sha256
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from csp import Source, query

ROOT = Path(__file__).resolve().parents[1]
DELIVERY = {"mediaType": "application/json", "stage": "response-body", "truncated": False}


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


@pytest.fixture(params=["request", "snapshot", "receipt"])
def contract(request):
    part = request.param
    schema = read_json(f"schemas/{part}.schema.json")
    Draft202012Validator.check_schema(schema)
    return part, Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def lab_cases():
    """Replay the samples of the lab example; a dataset stores no snapshot."""
    lab = Source(ROOT / "examples/lab")
    cases = {}
    for sample in lab.samples:
        snapshot, receipt = query(sample["request"], lab, delivery=DELIVERY)
        cases[sample["id"]] = {
            "request": sample["request"],
            "snapshot": snapshot,
            "receipt": receipt,
        }
    return cases


def test_lab_examples_match_contract(contract):
    part, validator = contract
    for case in lab_cases().values():
        validator.validate(case[part])


def test_request_needs_no_member_but_rejects_an_unknown_one():
    validator = Draft202012Validator(read_json("schemas/request.schema.json"))

    assert validator.is_valid({})
    assert not validator.is_valid({"type": ["page"]})


def test_item_needs_only_identity_and_availability_and_accepts_extra_members():
    validator = Draft202012Validator(read_json("schemas/snapshot.schema.json"))
    item = {"reference": "files/ward-map", "version": "1", "availableAt": "2025-11-20T12:00:00Z"}

    def valid(item):
        snapshot = {"version": "0.2.0", "asOf": item.get("availableAt"), "items": [item]}
        return validator.is_valid(snapshot) and validator.is_valid(snapshot | {"note": "x"})

    assert valid(item)
    assert valid(item | {"author": "ward clerk"})
    for member in item:
        assert not valid({key: value for key, value in item.items() if key != member})


def test_lab_examples_show_result_only_after_release():
    cases = lab_cases()
    before = cases["beforeRelease"]["snapshot"]
    released = cases["atRelease"]["snapshot"]
    order, result = released["items"]

    assert before["items"] == [order]
    assert result["validTime"] < before["asOf"] < result["availableAt"] == released["asOf"]

    for case in cases.values():
        snapshot = case["snapshot"]
        receipt = case["receipt"]
        payload = json.dumps(snapshot, separators=(",", ":")).encode("utf-8")

        assert sha256(payload).hexdigest() == receipt["bytesDigest"]
        assert receipt["items"] == [
            {
                "reference": item["reference"],
                "version": item["version"],
                "digest": sha256(
                    json.dumps(
                        {"content": item["content"]}, sort_keys=True, separators=(",", ":")
                    ).encode("utf-8")
                ).hexdigest(),
            }
            for item in snapshot["items"]
        ]
