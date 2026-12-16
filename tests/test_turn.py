import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import csp
from conformance.second.turn import turn_digest as second_digest
from csp.fhir import label, to_provenance
from csp.receipt import turn_digest

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "conformance/turns.json").read_text(encoding="utf-8"))
SCHEMA = json.loads((ROOT / "schemas/turn.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=Draft202012Validator.FORMAT_CHECKER)
DIGESTS = {name: letter * 64 for name, letter in (("snapshot", "a"), ("bytes", "b"), ("file", "c"))}
RECEIPT = {
    "version": "0.2.0",
    "asOf": "2026-01-01T16:00:00Z",
    "canonicalization": "csp-jcs-v1",
    "snapshotDigest": DIGESTS["snapshot"],
    "bytesDigest": DIGESTS["bytes"],
    "items": [],
}
NOTE = {"type": "note", "content": "Stable overnight."}
NOW = "2026-01-01T16:05:00Z"


def by_name(cases):
    return pytest.mark.parametrize("case", cases, ids=[case["name"] for case in cases])


def test_schema_is_valid():
    Draft202012Validator.check_schema(SCHEMA)


@by_name(CASES["valid"])
@pytest.mark.parametrize("digest", [turn_digest, second_digest], ids=["core", "second"])
def test_valid_turn_matches_schema_and_published_digest(case, digest):
    VALIDATOR.validate(json.loads(case["turn"]))

    assert digest(case["turn"]) == case["digest"]


@by_name(CASES["invalid"])
def test_invalid_turn_is_rejected(case):
    assert not VALIDATOR.is_valid(case["turn"])


def test_digest_ignores_layout_and_covers_extra_members_and_number_spelling():
    digests = {case["name"]: case["digest"] for case in CASES["valid"]}

    assert digests["full"] == digests["reorderedAndSpaced"]
    assert digests["decimalAsWritten"] != digests["decimalShortened"]
    assert len(set(digests.values())) == len(digests) - 1


def test_turn_links_receipts_and_read_files_to_output():
    turn, digest = csp.turn(
        [RECEIPT],
        [NOTE],
        read=[[DIGESTS["file"]]],
        producer={"model": {"id": "example-model"}},
        now=NOW,
    )

    VALIDATOR.validate(turn)
    assert turn == {
        "version": "0.2.0",
        "input": [
            {
                "snapshotDigest": DIGESTS["snapshot"],
                "bytesDigest": DIGESTS["bytes"],
                "attachments": [DIGESTS["file"]],
            }
        ],
        "output": [NOTE],
        "producer": {"model": {"id": "example-model"}},
        "producedAt": NOW,
    }
    assert digest == second_digest(json.dumps(turn))


def test_turn_without_receipts_producer_or_clock_is_still_valid():
    turn, _ = csp.turn([], [])

    VALIDATOR.validate(turn)
    assert turn.keys() == {"version", "input", "output", "producedAt"}


def test_turn_digest_does_not_depend_on_read_order_or_repeats():
    files = ["c" * 64, "d" * 64]

    _, first = csp.turn([RECEIPT], [NOTE], read=[files], now=NOW)
    _, second = csp.turn([RECEIPT], [NOTE], read=[[*reversed(files), files[0]]], now=NOW)

    assert first == second


def test_turn_digest_changes_with_output_and_extra_members():
    _, plain = csp.turn([RECEIPT], [NOTE], now=NOW)
    _, extra = csp.turn([RECEIPT], [NOTE | {"confidence": "high"}], now=NOW)

    assert plain != extra


@pytest.mark.parametrize("assigned", ["reference", "version", "availableAt"])
def test_turn_refuses_output_that_claims_to_be_saved(assigned):
    with pytest.raises(ValueError):
        csp.turn([RECEIPT], [NOTE | {assigned: "1"}], now=NOW)


def test_turn_refuses_malformed_arguments():
    with pytest.raises(ValueError):
        csp.turn([RECEIPT], [NOTE], read=[], now=NOW)
    with pytest.raises(ValueError):
        csp.turn([{"bytesDigest": DIGESTS["bytes"]}], [NOTE], now=NOW)
    with pytest.raises(ValueError):
        csp.turn([RECEIPT], [NOTE], now="2026-01-01")


def test_provenance_names_the_model_the_inputs_and_the_saved_output():
    turn, _ = csp.turn(
        [RECEIPT],
        [NOTE],
        read=[[DIGESTS["file"]]],
        producer={"model": {"id": "example-model", "version": "2026-01"}},
        now=NOW,
    )

    provenance = to_provenance(turn, ["DocumentReference/7"])

    assert provenance["resourceType"] == "Provenance"
    assert provenance["target"] == [{"reference": "DocumentReference/7"}]
    assert provenance["occurredDateTime"] == NOW
    assert provenance["authorization"][0]["concept"]["coding"][0]["code"] == "AIAST"
    agent = provenance["agent"][0]
    assert agent["who"] == {"reference": "#model"}
    assert agent["role"][0]["coding"][0]["code"] == "Artificial-Intelligence"
    device = provenance["contained"][0]
    assert device["resourceType"] == "Device" and device["id"] == "model"
    assert device["name"][0]["value"] == "example-model"
    assert device["version"] == [{"value": "2026-01"}]
    assert [
        (
            entity["role"],
            entity["what"]["identifier"]["type"]["text"],
            entity["what"]["identifier"]["value"],
        )
        for entity in provenance["entity"]
    ] == [
        ("source", "snapshotDigest", DIGESTS["snapshot"]),
        ("source", "attachmentDigest", DIGESTS["file"]),
    ]


def test_turn_keeps_its_output_when_the_caller_saves_the_items():
    note = dict(NOTE)

    turn, digest = csp.turn([RECEIPT], iter([note]), now=NOW)
    note["reference"] = "notes/7"

    assert turn["output"] == [NOTE]
    assert digest == second_digest(json.dumps(turn))


@pytest.mark.parametrize(
    "producer",
    [None, "nurse-agent", {"model": "example-model"}, {"model": {"id": "", "version": ""}}],
)
def test_provenance_accepts_any_producer(producer):
    turn, _ = csp.turn([], [NOTE], producer=producer, now=NOW)

    provenance = to_provenance(turn, ["DocumentReference/7"])

    assert provenance["agent"][0]["who"] == {"reference": "#model"}
    assert provenance["contained"][0].keys() == {"resourceType", "id", "type"}
    assert "entity" not in provenance


def test_provenance_needs_a_saved_output():
    turn, _ = csp.turn([RECEIPT], [NOTE], now=NOW)

    with pytest.raises(ValueError):
        to_provenance(turn, iter([]))


def test_label_marks_a_resource_once_and_keeps_its_other_labels():
    other = {"system": "http://terminology.hl7.org/CodeSystem/v3-Confidentiality", "code": "R"}
    resource = {"resourceType": "DocumentReference", "meta": {"security": [other]}}

    labeled = label(label(resource))

    assert [entry["code"] for entry in labeled["meta"]["security"]] == ["R", "AIAST"]
    assert resource["meta"]["security"] == [other]
