import json
from hashlib import sha256
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from csp.core.receipt import build_receipt, canonicalize_evidence

ROOT = Path(__file__).resolve().parents[1]
LAB_CASES = json.loads((ROOT / "examples/lab.json").read_text(encoding="utf-8"))


def receipt_metadata(case):
    return {key: case["receipt"][key] for key in ("policy", "projection", "coverage", "delivery")}


@pytest.mark.parametrize("case", LAB_CASES.values(), ids=LAB_CASES.keys())
def test_receipt_matches_lab_vector_and_schema(case):
    snapshot_json = json.dumps(case["snapshot"], separators=(",", ":")).encode("utf-8")
    receipt = build_receipt(snapshot_json, snapshot_json, **receipt_metadata(case))
    schema = json.loads((ROOT / "schemas/receipt.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER).validate(
        receipt
    )

    assert receipt == case["receipt"]


def test_evidence_digest_ignores_key_order_and_whitespace():
    case = LAB_CASES["atRelease"]
    original = json.dumps(case["snapshot"])
    reordered = json.dumps(case["snapshot"], sort_keys=True, indent=2)
    metadata = receipt_metadata(case)

    first = build_receipt(original, b"payload", **metadata)
    second = build_receipt(reordered, b"payload", **metadata)

    assert original != reordered
    assert first["evidenceDigest"] == second["evidenceDigest"]
    assert first["artifacts"] == second["artifacts"]


def test_evidence_digest_preserves_decimal_precision():
    case = LAB_CASES["atRelease"]
    snapshot_json = json.dumps(case["snapshot"], separators=(",", ":"))
    integer = snapshot_json.replace('"value":12', '"value":2')
    decimal = snapshot_json.replace('"value":12', '"value":2.00')
    metadata = receipt_metadata(case)

    canonical = canonicalize_evidence(decimal)

    assert b'"value":2.00' in canonical
    with_decimal = build_receipt(decimal, b"payload", **metadata)
    with_integer = build_receipt(integer, b"payload", **metadata)
    assert with_decimal["evidenceDigest"] == sha256(canonical).hexdigest()
    assert with_decimal["evidenceDigest"] != with_integer["evidenceDigest"]


def test_artifact_digests_preserve_decimal_precision():
    case = LAB_CASES["atRelease"]
    snapshot_json = json.dumps(case["snapshot"], separators=(",", ":"))
    one_place = snapshot_json.replace('"value":12', '"value":2.0')
    two_places = snapshot_json.replace('"value":12', '"value":2.00')
    metadata = receipt_metadata(case)

    first = build_receipt(one_place, b"payload", **metadata)
    second = build_receipt(two_places, b"payload", **metadata)

    assert first["evidenceDigest"] != second["evidenceDigest"]
    assert first["artifacts"][0] == second["artifacts"][0]
    assert first["artifacts"][1]["digest"] != second["artifacts"][1]["digest"]


def test_bytes_digest_tracks_delivery_independently_of_evidence():
    case = LAB_CASES["atRelease"]
    snapshot_json = json.dumps(case["snapshot"])
    metadata = receipt_metadata(case)
    complete = snapshot_json.encode("utf-8")
    truncated = complete[:32]

    first = build_receipt(snapshot_json, complete, **metadata)
    metadata["delivery"] = metadata["delivery"] | {"truncated": True}
    second = build_receipt(snapshot_json, truncated, **metadata)

    assert first["artifacts"] == second["artifacts"]
    assert first["evidenceDigest"] == second["evidenceDigest"]
    assert first["bytesDigest"] == sha256(complete).hexdigest()
    assert second["bytesDigest"] == sha256(truncated).hexdigest()
    assert first["bytesDigest"] != second["bytesDigest"]
    assert second["delivery"]["truncated"] is True


def test_canonicalization_uses_utf16_order_and_preserves_exponent_tokens():
    original = r'{"\ue000":2.00E+0,"\ud83d\ude00":"\u000f/","values":[-0,"2.00",true,null]}'
    expected = '{"values":[0,"2.00",true,null],"😀":"\\u000f/","\ue000":2.00E+0}'

    assert canonicalize_evidence(original) == expected.encode("utf-8")


@pytest.mark.parametrize("invalid", ['{"x":1,"x":2}', '{"x":NaN}', r'{"x":"\ud800"}'])
def test_canonicalization_rejects_ambiguous_or_invalid_json(invalid):
    with pytest.raises(ValueError):
        canonicalize_evidence(invalid)


def test_canonicalization_requires_original_json():
    with pytest.raises(TypeError):
        canonicalize_evidence({"value": 2.0})
