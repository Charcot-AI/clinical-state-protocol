import json
from hashlib import sha256
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from csp import Source, query
from csp.receipt import build_receipt, canonicalize

ROOT = Path(__file__).resolve().parents[1]
LAB = Source(ROOT / "examples/lab")
# A dataset stores no snapshot: each sample is replayed, and pins the digest to expect.
LAB_CASES = {
    sample["id"]: {
        "snapshot": query(sample["request"], LAB)[0],
        "snapshotDigest": sample["snapshotDigest"],
    }
    for sample in LAB.samples
}


def receipt_metadata(case):
    return {
        "policy": {"historical": "1", "current": "1"},
        "projection": {"id": "lab", "version": "1"},
        "coverage": {"source": "synthetic-record", "channel": "lab", "cut": LAB.cut},
        "delivery": {"mediaType": "application/json", "stage": "response-body", "truncated": False},
    }


@pytest.mark.parametrize("case", LAB_CASES.values(), ids=LAB_CASES.keys())
def test_receipt_matches_lab_vector_and_schema(case):
    snapshot_json = json.dumps(case["snapshot"], separators=(",", ":")).encode("utf-8")
    receipt = build_receipt(snapshot_json, snapshot_json, **receipt_metadata(case))
    schema = json.loads((ROOT / "schemas/receipt.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER).validate(
        receipt
    )

    assert receipt["snapshotDigest"] == case["snapshotDigest"]
    assert receipt["bytesDigest"] == sha256(snapshot_json).hexdigest()
    assert [item["reference"] for item in receipt["items"]] == [
        item["reference"] for item in case["snapshot"]["items"]
    ]


def test_snapshot_digest_ignores_key_order_and_whitespace():
    case = LAB_CASES["atRelease"]
    original = json.dumps(case["snapshot"])
    reordered = json.dumps(case["snapshot"], sort_keys=True, indent=2)
    metadata = receipt_metadata(case)

    first = build_receipt(original, b"payload", **metadata)
    second = build_receipt(reordered, b"payload", **metadata)

    assert original != reordered
    assert first["snapshotDigest"] == second["snapshotDigest"]
    assert first["items"] == second["items"]


def test_snapshot_digest_preserves_decimal_precision():
    case = LAB_CASES["atRelease"]
    snapshot_json = json.dumps(case["snapshot"], separators=(",", ":"))
    integer = snapshot_json.replace('"value":12', '"value":2')
    decimal = snapshot_json.replace('"value":12', '"value":2.00')
    metadata = receipt_metadata(case)

    canonical = canonicalize(decimal)

    assert b'"value":2.00' in canonical
    with_decimal = build_receipt(decimal, b"payload", **metadata)
    with_integer = build_receipt(integer, b"payload", **metadata)
    assert with_decimal["snapshotDigest"] == sha256(canonical).hexdigest()
    assert with_decimal["snapshotDigest"] != with_integer["snapshotDigest"]


def test_item_digests_preserve_decimal_precision():
    case = LAB_CASES["atRelease"]
    snapshot_json = json.dumps(case["snapshot"], separators=(",", ":"))
    one_place = snapshot_json.replace('"value":12', '"value":2.0')
    two_places = snapshot_json.replace('"value":12', '"value":2.00')
    metadata = receipt_metadata(case)

    first = build_receipt(one_place, b"payload", **metadata)
    second = build_receipt(two_places, b"payload", **metadata)

    assert first["snapshotDigest"] != second["snapshotDigest"]
    assert first["items"][0] == second["items"][0]
    assert first["items"][1]["digest"] != second["items"][1]["digest"]


def test_bytes_digest_tracks_delivery_independently_of_the_snapshot():
    case = LAB_CASES["atRelease"]
    snapshot_json = json.dumps(case["snapshot"])
    metadata = receipt_metadata(case)
    complete = snapshot_json.encode("utf-8")
    truncated = complete[:32]

    first = build_receipt(snapshot_json, complete, **metadata)
    metadata["delivery"] = metadata["delivery"] | {"truncated": True}
    second = build_receipt(snapshot_json, truncated, **metadata)

    assert first["items"] == second["items"]
    assert first["snapshotDigest"] == second["snapshotDigest"]
    assert first["bytesDigest"] == sha256(complete).hexdigest()
    assert second["bytesDigest"] == sha256(truncated).hexdigest()
    assert first["bytesDigest"] != second["bytesDigest"]
    assert second["delivery"]["truncated"] is True


def test_canonicalization_uses_utf16_order_and_preserves_exponent_tokens():
    original = r'{"\ue000":2.00E+0,"\ud83d\ude00":"\u000f/","values":[-0,"2.00",true,null]}'
    expected = '{"values":[0,"2.00",true,null],"😀":"\\u000f/","\ue000":2.00E+0}'

    assert canonicalize(original) == expected.encode("utf-8")


@pytest.mark.parametrize("invalid", ['{"x":1,"x":2}', '{"x":NaN}', r'{"x":"\ud800"}'])
def test_canonicalization_rejects_ambiguous_or_invalid_json(invalid):
    with pytest.raises(ValueError):
        canonicalize(invalid)


def test_canonicalization_requires_original_json():
    with pytest.raises(TypeError):
        canonicalize({"value": 2.0})


def test_item_digest_covers_content_and_attachments_only():
    item = {"reference": "files/ward-map", "version": "1", "availableAt": "2025-11-20T12:00:00Z"}
    file = {"mediaType": "image/png", "size": 20480, "digest": "3a" * 32}

    def digest(**members):
        snapshot = {"version": "0.2.0", "asOf": item["availableAt"], "items": [item | members]}
        return build_receipt(json.dumps(snapshot))["items"][0]["digest"]

    assert digest(attachments=[file]) != digest()
    assert digest(attachments=[file]) != digest(attachments=[file | {"size": 1}])
    assert digest(content="a") != digest(content="b")
    assert digest(content="a") == digest(content="a", type="note", subject="ward/4")


def test_receipt_states_only_what_was_declared():
    snapshot = {"version": "0.2.0", "asOf": "2025-11-20T12:00:00Z", "items": []}
    receipt = build_receipt(json.dumps(snapshot), coverage={"cut": "2025-12-01T00:00:00Z"})
    schema = json.loads((ROOT / "schemas/receipt.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER).validate(
        receipt
    )

    assert set(receipt) == {
        "version",
        "asOf",
        "coverage",
        "canonicalization",
        "snapshotDigest",
        "items",
    }
