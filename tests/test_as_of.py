import json
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from csp.core.as_of import HistoryUnavailable, query

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def lab():
    cases = json.loads((ROOT / "examples/lab.json").read_text(encoding="utf-8"))
    before, released = (cases[key]["request"] for key in ("beforeRelease", "atRelease"))
    order, result = [item["resource"] for item in cases["atRelease"]["snapshot"]["evidence"]]
    order.update(occurrenceDateTime="2026-01-01T09:00:00Z")
    order["meta"]["lastUpdated"] = "2026-01-01T08:55:00Z"
    result["meta"]["lastUpdated"] = result["issued"]
    coverage = {
        **cases["atRelease"]["receipt"]["coverage"],
        "patient": released["patient"],
    }
    return before, released, [order, result], coverage


def test_lab_replay_respects_release_cutoff(lab):
    before, released, versions, coverage = lab
    schema = json.loads((ROOT / "schemas/snapshot.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    early = query(before, versions, coverage=coverage)
    late = query(released, versions, coverage=coverage)
    for snapshot in (early, late):
        validator.validate(snapshot)

    order, result = late["evidence"]
    assert early["evidence"] == [order]
    assert order["reference"] == "ServiceRequest/lab-order"
    assert result == {
        "reference": "Observation/lab-result",
        "version": "1",
        "validTime": "2026-01-01T09:00:00Z",
        "availableAt": "2026-01-01T11:00:00Z",
        "resource": versions[1],
    }


def test_evidence_order_does_not_depend_on_source_order(lab):
    _, released, versions, coverage = lab
    simultaneous = deepcopy(versions[1])
    simultaneous["id"] = "another-result"
    versions.append(simultaneous)

    snapshot = query(released, versions, coverage=coverage)
    assert [item["reference"] for item in snapshot["evidence"]] == [
        "ServiceRequest/lab-order",
        "Observation/another-result",
        "Observation/lab-result",
    ]
    assert query(released, versions[::-1], coverage=coverage) == snapshot


def test_publication_can_be_later_than_storage(lab):
    before, released, versions, coverage = lab
    versions[1]["meta"]["lastUpdated"] = "2026-01-01T09:05:00Z"
    assert len(query(before, versions, coverage=coverage)["evidence"]) == 1
    assert (
        query(released, versions, coverage=coverage)["evidence"][1]["availableAt"]
        == versions[1]["issued"]
    )


def test_correction_cannot_use_earlier_release_time_or_revive_old_version(lab):
    _, released, versions, coverage = lab
    correction = deepcopy(versions[1])
    correction["meta"] = {"versionId": "corrected", "lastUpdated": "2026-01-01T12:00:00Z"}
    correction["status"] = "corrected"
    correction["effectiveDateTime"] = released["validTime"]["end"]
    versions.insert(0, correction)
    later = {**released, "asOf": correction["meta"]["lastUpdated"]}
    coverage["cut"] = later["asOf"]

    assert query(released, versions, coverage=coverage)["evidence"][0]["version"] == "1"
    assert [
        item["reference"] for item in query(later, versions, coverage=coverage)["evidence"]
    ] == ["ServiceRequest/lab-order"]
    later["validTime"]["end"] = "2026-01-03T00:00:00Z"
    coverage.pop("window")
    corrected = query(later, versions, coverage=coverage)["evidence"][-1]
    assert corrected["version"] == "corrected"
    assert corrected["availableAt"] == later["asOf"]


def test_retraction_only_takes_effect_when_visible(lab):
    _, released, versions, coverage = lab
    retraction = deepcopy(versions[1])
    retraction["meta"] = {"versionId": "retracted", "lastUpdated": "2026-01-01T12:00:00Z"}
    retraction["status"] = "entered-in-error"
    later = {**released, "asOf": retraction["meta"]["lastUpdated"]}
    coverage["cut"] = later["asOf"]
    versions.append(retraction)

    assert len(query(released, versions, coverage=coverage)["evidence"]) == 2
    assert len(query(later, versions, coverage=coverage)["evidence"]) == 1


def test_refuses_unproven_coverage(lab):
    before, released, versions, coverage = lab
    for manifest in (None, {**coverage, "cut": before["asOf"]}):
        with pytest.raises(HistoryUnavailable) as refusal:
            query(released, versions, coverage=manifest)
        assert refusal.value.code == "historyUnavailable"


@pytest.mark.parametrize("last_updated", [None, "2026-01-01T11:00:00"])
def test_refuses_missing_or_ambiguous_availability(lab, last_updated):
    before, _, versions, coverage = lab
    versions[1]["meta"]["lastUpdated"] = last_updated
    with pytest.raises(HistoryUnavailable):
        query(before, versions, coverage=coverage)


def test_storage_time_alone_does_not_prove_result_release(lab):
    _, released, versions, coverage = lab
    del versions[1]["issued"]
    with pytest.raises(HistoryUnavailable):
        query(released, versions, coverage=coverage)


def test_refuses_tied_versions_even_across_offsets(lab):
    _, released, versions, coverage = lab
    tied = deepcopy(versions[1])
    tied["meta"] = {"versionId": "other", "lastUpdated": "2026-01-01T12:00:00+01:00"}
    with pytest.raises(HistoryUnavailable):
        query(released, [*versions, tied], coverage=coverage)
