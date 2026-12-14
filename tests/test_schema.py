import json
from hashlib import sha256
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


@pytest.fixture(params=["request", "snapshot", "receipt"])
def contract(request):
    part = request.param
    schema = read_json(f"schemas/{part}.schema.json")
    Draft202012Validator.check_schema(schema)
    return part, Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def test_lab_examples_match_contract(contract):
    part, validator = contract
    for case in read_json("examples/lab.json").values():
        validator.validate(case[part])


@pytest.mark.parametrize("field", ["asOf", "purposeOfUse", "projection"])
def test_request_requires_cutoff_purpose_and_projection(field):
    request = read_json("examples/lab.json")["beforeRelease"]["request"]
    schema = read_json("schemas/request.schema.json")
    del request[field]

    assert not Draft202012Validator(schema).is_valid(request)


def test_lab_examples_show_result_only_after_release():
    cases = read_json("examples/lab.json")
    before = cases["beforeRelease"]["snapshot"]
    released = cases["atRelease"]["snapshot"]
    order, result = released["evidence"]

    assert before["evidence"] == [order]
    assert result["validTime"] < before["asOf"] < result["availableAt"] == released["asOf"]

    for case in cases.values():
        snapshot = case["snapshot"]
        receipt = case["receipt"]
        payload = json.dumps(snapshot, separators=(",", ":")).encode("utf-8")

        assert sha256(payload).hexdigest() == receipt["bytesDigest"]
        assert receipt["artifacts"] == [
            {
                "reference": item["reference"],
                "version": item["version"],
                "digest": sha256(
                    json.dumps(
                        item["resource"], sort_keys=True, separators=(",", ":")
                    ).encode("utf-8")
                ).hexdigest(),
            }
            for item in snapshot["evidence"]
        ]
