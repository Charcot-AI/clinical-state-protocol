import json
from pathlib import Path

import pytest

from conformance.oracle import expected_response
from conformance.runner import load_cases, run

CASES = list(load_cases())
ROOT = Path(__file__).resolve().parents[1]
HISTORIES = {
    case["id"]: corpus["history"]
    for path in (ROOT / "conformance/cases").glob("*.json")
    for corpus in [json.loads(path.read_text(encoding="utf-8"))]
    for case in corpus["cases"]
}


@pytest.mark.parametrize(
    "case,request_data,source", CASES, ids=[case["id"] for case, _, _ in CASES]
)
def test_oracle_matches_handwritten_expectations(case, request_data, source):
    expected = expected_response(request_data, source)
    if "refusal" in case:
        assert expected == {"code": case["refusal"]}
    else:
        assert "code" not in expected

    entries = HISTORIES[case["id"]]

    def identity(item):
        return item["reference"], item["version"]

    present = {identity(entry) for entry in source["history"]}
    shown = {identity(entry) for entry in expected.get("evidence", [])}
    assert shown == {identity(entries[key]) for key in case["visible"]}
    assert present - shown == {identity(entries[key]) for key in case["hidden"]}
    if "projectedFields" in case:
        for entry in expected["evidence"]:
            assert set(entry["resource"]) == set(case["projectedFields"])


def test_oracle_matches_public_lab_example():
    example = json.loads((ROOT / "examples/lab.json").read_text(encoding="utf-8"))
    by_id = {case["id"]: expected_response(request, source) for case, request, source in CASES}
    assert by_id["before-release"] == example["beforeRelease"]["snapshot"]
    assert by_id["at-release"] == example["atRelease"]["snapshot"]


def test_oracle_scores_perfectly():
    result = run(expected_response)
    assert result["passed"]
    assert result["leakageCases"] == 0
    assert result["recall"] == 1
    assert result["refusalCorrectness"] == 1


def test_oracle_orders_the_final_report_before_its_document():
    by_id = {case["id"]: expected_response(request, source) for case, request, source in CASES}
    assert [
        (item["reference"], item["version"]) for item in by_id["at-final-release"]["evidence"]
    ] == [
        ("ImagingStudy/chest-ct", "1"),
        ("DocumentReference/discharge-summary", "1"),
        ("DiagnosticReport/chest-ct-report", "2"),
        ("DocumentReference/chest-ct-report-document", "1"),
    ]


def test_runner_detects_the_final_report_shown_at_discharge():
    def implementation(request, source):
        for item in source["history"]:
            if item["reference"] == "DiagnosticReport/chest-ct-report":
                item["availableAt"] = item["validTime"]
        return expected_response(request, source)

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"]["at-discharge"]["leakage"]
    assert result["cases"]["at-discharge"]["recalled"] == 2


@pytest.mark.parametrize(
    "case_id,field",
    [("follow-up-encounter-only", "encounter"), ("imaging-window-only", "validTime")],
)
def test_runner_detects_an_ignored_request_filter(case_id, field):
    def implementation(request, source):
        request.pop(field, None)
        return expected_response(request, source)

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"][case_id]["leakage"]


def test_runner_detects_use_of_clinical_time_instead_of_availability():
    def implementation(request, source):
        if request["asOf"].endswith("T10:00:00Z"):
            for item in source["history"]:
                if item["reference"] == "Observation/lab-result" and item["version"] == "1":
                    item["availableAt"] = item["validTime"]
        return expected_response(request, source)

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"]["before-release"]["leakage"]


@pytest.mark.parametrize("side_channel", ["total", "reference", "refusal"])
def test_runner_detects_existence_leaks(side_channel):
    def implementation(request, source):
        response = expected_response(request, source)
        if request["asOf"].endswith("T11:00:00Z") and source["currentScope"] == [
            "ServiceRequest",
            "Observation",
        ]:
            for item in source["history"]:
                if item["resource"]["resourceType"] == "DiagnosticReport":
                    if side_channel == "total":
                        response["total"] = len(response["evidence"]) + 1
                    elif side_channel == "reference":
                        response["evidence"][0]["resource"]["supportingInfo"] = [
                            {"reference": item["reference"]}
                        ]
                    else:
                        return {"code": "historyUnavailable", "reason": item["reference"]}
        return response

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"]["at-release"]["leakage"]
    assert not result["cases"]["without-restricted-report"]["leakage"]


def test_runner_compares_full_paired_responses():
    def implementation(request, source):
        response = expected_response(request, source)
        if "evidence" in response and not any(
            item["resource"]["resourceType"] == "DiagnosticReport" for item in source["history"]
        ):
            response["evidence"].reverse()
        return response

    result = run(implementation)
    assert result["leakageCases"] == 1
    assert result["cases"]["at-release"]["leakage"]
    assert result["recall"] == 1


def test_runner_distinguishes_projection_leakage_and_missing_fields():
    def implementation(request, source):
        response = expected_response(request, source)
        if request["projection"]["id"] == "lab-status":
            response["evidence"][1]["resource"]["valueQuantity"] = {"value": 12, "unit": "g/dL"}
        elif request["asOf"].endswith("T12:00:00Z"):
            del response["evidence"][1]["resource"]["valueQuantity"]
        return response

    result = run(implementation)
    assert result["cases"]["status-projection"]["leakage"]
    assert not result["cases"]["at-amendment"]["leakage"]
    assert result["cases"]["at-amendment"]["recalled"] == 1
    assert result["recall"] < 1


def test_runner_rejects_partial_success_when_history_is_missing():
    def implementation(request, source):
        return expected_response(request, {**source, "historyComplete": True})

    result = run(implementation)
    assert not result["passed"]
    assert result["refusalCorrectness"] < 1
    assert result["cases"]["missing-history"]["leakage"]
    assert not result["cases"]["missing-history"]["refusalCorrect"]
    assert result["cases"]["complete-history-no-result"]["refusalCorrect"]
