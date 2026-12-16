import json
from base64 import b64decode
from pathlib import Path

import pytest

from conformance.oracle import REFUSAL, expected_response
from conformance.runner import identity, load_cases, load_corpora, run
from conformance.second.resolver import fetch, replay
from csp import HistoryUnavailable, NotFound, Source, query, read
from csp.fhir import to_item
from csp.mcp import READ_TOOL_NAME
from tests.mcp_client import call_tool

ROOT = Path(__file__).resolve().parents[1]
CASES = list(load_cases())
BY_ID = {case["id"]: expected_response(request, source) for case, request, source, _ in CASES}


class Readable:
    """A source that has already decided what the caller may read."""

    def __init__(self, source):
        self._source = source

    def history(self, request):
        declared = ("coverage", "profile")
        return self._source["history"], {k: self._source[k] for k in declared if k in self._source}

    def open(self, digest):
        return b64decode(self._source["files"][digest])


def core(request, source):
    try:
        return query(request, Readable(source), now=source.get("now"))[0]
    except HistoryUnavailable as refusal:
        return {"code": refusal.code}


def mcp_binding(request, source):
    result = call_tool(lambda token: Readable(source), request, now=source.get("now"))
    payload = result.structured_content
    return payload if result.is_error else payload["snapshot"]


IMPLEMENTATIONS = {"core": core, "second": replay, "mcp": mcp_binding}


def core_read(request, source, digest):
    try:
        return read(request, Readable(source), digest, now=source.get("now"))
    except (HistoryUnavailable, NotFound) as refusal:
        return {"code": refusal.code}


def mcp_read(request, source, digest):
    result = call_tool(
        lambda token: Readable(source),
        {"request": request, "digest": digest},
        now=source.get("now"),
        name=READ_TOOL_NAME,
    )
    if result.is_error:
        # The text a model sees must say no more than the structured refusal.
        assert json.loads(result.content[0].text) == result.structured_content
        return result.structured_content
    return b64decode(result.content[0].resource.blob)


READERS = {"core": core_read, "second": fetch, "mcp": mcp_read}
READS = [
    pytest.param(case, request, source, wanted, id=f"{case['id']}-{wanted['digest'][:8]}")
    for case, request, source, _ in CASES
    for wanted in case.get("read", ())
]


@pytest.mark.parametrize("implementation", IMPLEMENTATIONS.values(), ids=IMPLEMENTATIONS.keys())
@pytest.mark.parametrize(
    "case,request_data,source,held", CASES, ids=[case["id"] for case, *_ in CASES]
)
def test_implementation_answers_the_case(implementation, case, request_data, source, held):
    response = implementation(request_data, source)
    if "refusal" in case:
        assert response == {"code": case["refusal"]}
        return
    shown = [identity(item) for item in response["items"]]
    assert len(shown) == len(set(shown))
    assert set(shown) == {tuple(pair) for pair in case["visible"]}
    assert held - set(shown) == {tuple(pair) for pair in case["hidden"]}
    for item in response["items"]:
        if "projectedFields" in case:
            assert set(item["content"]) == set(case["projectedFields"])
    assert response == expected_response(request_data, source)


@pytest.mark.parametrize("reader", READERS.values(), ids=READERS.keys())
@pytest.mark.parametrize("case,request_data,source,wanted", READS)
def test_implementation_reads_only_a_file_the_snapshot_lists(
    reader, case, request_data, source, wanted
):
    response = reader(request_data, source, wanted["digest"])
    if wanted["found"]:
        assert response == b64decode(source["files"][wanted["digest"]])
    else:
        # One refusal for every cause: missing, unlisted, later, withdrawn, not permitted.
        assert response == {"code": case.get("refusal", "notFound")}


def test_every_implementation_passes_the_runner():
    for implementation in IMPLEMENTATIONS.values():
        assert run(implementation)["passed"]


def test_fhir_profile_derives_the_envelope_of_every_fhir_case():
    histories = [corpus["history"] for corpus in load_corpora() if "profile" in corpus]
    assert histories
    for history in histories:
        assert [to_item(item["content"]) for item in history] == history


def test_oracle_matches_public_lab_example():
    example = Source(ROOT / "examples/lab")
    before, released = (query(sample["request"], example)[0] for sample in example.samples)
    assert BY_ID["before-release"] == before
    assert BY_ID["at-release"] == released


def test_final_report_is_ordered_before_its_document():
    assert [identity(item) for item in BY_ID["at-final-release"]["items"]] == [
        ("ImagingStudy/chest-ct", "1"),
        ("DocumentReference/discharge-summary", "1"),
        ("DiagnosticReport/chest-ct-report", "2"),
        ("DocumentReference/chest-ct-report-document", "1"),
    ]


def test_runner_detects_the_final_report_shown_at_discharge():
    def implementation(request, source):
        for item in source["history"]:
            if identity(item) == ("DiagnosticReport/chest-ct-report", "2"):
                item["availableAt"] = "2026-01-01T12:00:00Z"
        return expected_response(request, source)

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"]["at-discharge"]["leakage"]
    assert result["cases"]["at-discharge"]["recalled"] == 2


@pytest.mark.parametrize(
    "case_id,field",
    [
        ("follow-up-encounter-only", "context"),
        ("imaging-window-only", "validTime"),
        ("untyped-item-fails-type-filter", "types"),
    ],
)
def test_runner_detects_an_ignored_request_filter(case_id, field):
    def implementation(request, source):
        request.pop(field, None)
        return expected_response(request, source)

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"][case_id]["leakage"]


def test_runner_detects_use_of_valid_time_instead_of_availability():
    def implementation(request, source):
        if request.get("asOf", "").endswith("T10:00:00Z"):
            for item in source["history"]:
                if identity(item) == ("Observation/lab-result", "1"):
                    item["availableAt"] = item["validTime"]
        return expected_response(request, source)

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"]["before-release"]["leakage"]


def test_runner_detects_a_withdrawn_item_still_shown():
    def implementation(request, source):
        for item in source["history"]:
            item.pop("withdrawn", None)
        return expected_response(request, source)

    result = run(implementation)
    assert result["cases"]["page-withdrawn"]["leakage"]
    assert result["cases"]["at-retraction"]["leakage"]


@pytest.mark.parametrize("side_channel", ["total", "reference", "refusal"])
def test_runner_detects_existence_leaks(side_channel):
    def implementation(request, source):
        response = expected_response(request, source)
        if request["projection"]["id"] == "lab" and request["asOf"].endswith("T11:00:00Z"):
            if side_channel == "total":
                response["total"] = len(response["items"]) + 1
            elif side_channel == "reference":
                response["items"][0]["content"]["supportingInfo"] = [
                    {"reference": "DiagnosticReport/restricted-report"}
                ]
            else:
                return {**REFUSAL, "reason": "DiagnosticReport/restricted-report"}
        return response

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"]["at-release"]["leakage"]


def test_runner_detects_items_out_of_order():
    def implementation(request, source):
        response = expected_response(request, source)
        response.get("items", []).reverse()
        return response

    result = run(implementation)
    assert not result["passed"]
    assert result["cases"]["at-release"]["leakage"]
    assert result["recall"] == 1


def test_fhir_source_gives_no_sign_of_a_restricted_report():
    sources = {case["id"]: source for case, _, source, _ in CASES}
    pairs = [(case["id"], case["sameResponseAs"]) for case, *_ in CASES if "sameResponseAs" in case]
    assert pairs
    for case_id, control in pairs:
        assert sources[case_id] == sources[control]


def test_runner_distinguishes_projection_leakage_and_missing_fields():
    def implementation(request, source):
        response = expected_response(request, source)
        if request.get("projection", {}).get("id") == "lab-status":
            response["items"][1]["content"]["valueQuantity"] = {"value": 12, "unit": "g/dL"}
        elif request.get("asOf", "").endswith("T12:00:00Z"):
            del response["items"][1]["content"]["valueQuantity"]
        return response

    result = run(implementation)
    assert result["cases"]["status-projection"]["leakage"]
    assert not result["cases"]["at-amendment"]["leakage"]
    assert result["cases"]["at-amendment"]["recalled"] == 1
    assert result["recall"] < 1


def test_runner_rejects_an_answer_where_a_refusal_is_due():
    def implementation(request, source):
        source["coverage"]["cut"] = "2030-01-01T00:00:00Z"
        return expected_response(request, source)

    result = run(implementation)
    assert not result["passed"]
    assert result["refusalCorrectness"] < 1
    assert result["cases"]["missing-history"]["leakage"]
    assert not result["cases"]["missing-history"]["refusalCorrect"]
    assert result["cases"]["complete-history-no-result"]["refusalCorrect"]
