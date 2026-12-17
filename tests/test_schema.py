import json
from hashlib import sha256

import pytest

from conformance.runner import ROOT, validator
from csp import Source, query

DELIVERY = {"mediaType": "application/json", "stage": "response-body", "truncated": False}


@pytest.fixture(params=["request", "snapshot", "receipt"])
def contract(request):
    return request.param, validator(request.param)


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
    part, schema = contract
    for case in lab_cases().values():
        schema.validate(case[part])


def test_request_needs_no_member_but_rejects_an_unknown_one():
    request = validator("request")

    assert request.is_valid({})
    assert not request.is_valid({"type": ["page"]})


def test_request_purpose_is_a_nonempty_string():
    request = validator("request")
    coding = {"system": "http://terminology.hl7.org/CodeSystem/v3-ActReason", "code": "TREAT"}

    assert request.is_valid({"purpose": "billing"})
    assert not request.is_valid({"purpose": ""})
    assert not request.is_valid({"purpose": coding})
    assert not request.is_valid({"purposeOfUse": coding})


def test_receipt_policy_is_any_object_with_a_member():
    receipt = validator("receipt")
    declared = query({}, Source(ROOT / "conformance/cases/wiki"), now="2025-12-01T00:00:00Z")[1]

    assert receipt.is_valid(declared | {"policy": {"rules": "7"}})
    assert not receipt.is_valid(declared | {"policy": {}})


def test_item_needs_only_identity_and_availability_and_accepts_extra_members():
    snapshot = validator("snapshot")
    item = {"reference": "files/ward-map", "version": "1", "availableAt": "2025-11-20T12:00:00Z"}

    def valid(item):
        return snapshot.is_valid(
            {"version": "0.2.0", "asOf": item.get("availableAt"), "items": [item]}
        )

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
