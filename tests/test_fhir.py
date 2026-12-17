import json
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256

import httpx
import pytest

from conformance.runner import CASES, load_corpus
from csp import HistoryUnavailable, NotFound, query, read
from csp.fhir import Records, Server, to_item

BASE = "https://fhir.example.test/fhir"
SOURCE = "Synthetic FHIR Server"
CUT = "2026-01-04T00:00:00Z"
PURPOSE = "http://terminology.hl7.org/CodeSystem/v3-ActReason|TREAT"
REQUEST = {"asOf": "2026-01-03T10:00:00Z", "subject": "Patient/example", "purpose": PURPOSE}
COVERAGE = {"source": SOURCE, "cut": CUT, "subject": "Patient/example"}


def resources(name):
    corpus = load_corpus(CASES / name)
    return {
        (item["reference"], item["version"]): deepcopy(item["content"])
        for item in corpus["history"]
    }


@pytest.fixture
def imaging():
    return resources("imaging")


@pytest.fixture
def result():
    return resources("lab")["Observation/lab-result", "1"]


def references(snapshot):
    return [item["reference"] for item in snapshot["items"]]


def capability(*kinds, fhir_version="5.0.0", versioning="versioned-update", history=True):
    return {
        "resourceType": "CapabilityStatement",
        "fhirVersion": fhir_version,
        "software": {"name": SOURCE},
        "rest": [
            {
                "mode": "server",
                "resource": [
                    {
                        "type": kind,
                        "versioning": versioning,
                        "interaction": [{"code": "history-type" if history else "read"}],
                    }
                    for kind in kinds
                ],
            }
        ],
    }


def bundle(*versions, cut=CUT, total=None, next_url=None):
    page = {
        "resourceType": "Bundle",
        "type": "history",
        "total": len(versions) if total is None else total,
        "entry": [{"resource": version} for version in versions],
    }
    if cut is not None:
        page["timestamp"] = cut
    if next_url is not None:
        page["link"] = [{"relation": "next", "url": next_url}]
    return page


@pytest.fixture
def server():
    """Build a server source that replays recorded responses in order."""
    clients = []

    def make(*responses, headers=None, coverage=COVERAGE, claims=None):
        def respond(request):
            assert request.method == "GET"
            assert remaining, "Unexpected request"
            url, response, tag = remaining.pop(0)
            assert str(request.url) == BASE + url
            assert request.headers.get("If-None-Match") == tag
            if isinstance(response, httpx.Response):
                return response
            return httpx.Response(200, json=response)

        remaining = list(responses)
        client = httpx.Client(transport=httpx.MockTransport(respond))
        clients.append((client, remaining))
        return Server(
            BASE,
            coverage,
            client=client,
            page_size=2,
            headers=headers,
            scopes=["patient/*.rs"],
            claims=claims,
        )

    yield make
    for client, remaining in clients:
        client.close()
        assert not remaining, "Not all recorded responses were used"


def observations(request=REQUEST):
    return {**request, "types": ["Observation"]}


def one_page(kind, *versions):
    return [
        (f"/{kind}/_history?_count=2", bundle(*versions), None),
        (f"/{kind}/_history?_count=1", bundle(*versions[:1], total=len(versions)), None),
    ]


def test_context_selects_the_document_of_that_encounter(imaging):
    request = {**REQUEST, "context": "Encounter/emergency-visit", "types": ["DocumentReference"]}
    source = Records(list(imaging.values()), COVERAGE, scopes=["patient/*.rs"])

    snapshot, receipt = query(request, source)

    assert references(snapshot) == [
        "DocumentReference/discharge-summary",
        "DocumentReference/chest-ct-report-document",
    ]
    assert snapshot["profile"] == "http://hl7.org/fhir/R5"
    assert receipt["coverage"] == COVERAGE


@pytest.mark.parametrize(
    ("purpose", "expected"),
    [
        (PURPOSE, ["ServiceRequest/lab-order", "Observation/lab-result"]),
        ("http://terminology.hl7.org/CodeSystem/v3-ActReason|HRESCH", ["ServiceRequest/lab-order"]),
        ("https://example.test/purposes|TREAT", []),
        ("TREAT", []),
        (None, []),
    ],
    ids=["treatment", "research", "same-code-other-system", "code-without-system", "no-purpose"],
)
def test_purpose_token_selects_the_types_the_historical_policy_allows(purpose, expected):
    lab = resources("lab")
    source = Records(
        [lab["ServiceRequest/lab-order", "1"], lab["Observation/lab-result", "1"]],
        COVERAGE,
        scopes=["patient/*.rs"],
        historical_types_by_purpose={
            PURPOSE: ["ServiceRequest", "Observation"],
            "http://terminology.hl7.org/CodeSystem/v3-ActReason|HRESCH": ["ServiceRequest"],
        },
    )
    request = {key: value for key, value in REQUEST.items() if key != "purpose"}
    if purpose is not None:
        request["purpose"] = purpose

    snapshot, receipt = query(request, source)

    assert references(snapshot) == expected
    assert receipt["policy"] == {"historical": "1", "current": "1"}


def test_unreleased_result_does_not_refuse_a_request_for_other_types(result):
    del result["issued"]
    order = resources("lab")["ServiceRequest/lab-order", "1"]
    source = Records([order, result], COVERAGE, scopes=["patient/*.rs"])

    snapshot, _ = query({**REQUEST, "types": ["ServiceRequest"]}, source)

    assert references(snapshot) == ["ServiceRequest/lab-order"]
    with pytest.raises(HistoryUnavailable):
        query(observations(), source)


def test_patient_grant_ignores_the_deletion_of_a_record_it_does_not_cover(result):
    stray = {"resourceType": "Observation", "id": "other", "status": "entered-in-error"}
    stray["meta"] = {"versionId": "2"}
    grant = {"scopes": ["patient/*.rs"], "claims": {"patient": "Patient/example"}}

    snapshot, _ = query(observations(), Records([result, stray], COVERAGE, **grant))

    assert references(snapshot) == ["Observation/lab-result"]


def test_record_corrected_to_another_patient_leaves_the_first_patient(result):
    moved = deepcopy(result)
    moved["subject"] = {"reference": "Patient/other"}
    moved["meta"] = {"versionId": "2", "lastUpdated": "2026-01-02T10:00:00Z"}
    moved["issued"] = "2026-01-02T10:00:00Z"
    grant = {"scopes": ["patient/*.rs"], "claims": {"patient": "Patient/example"}}

    snapshot, _ = query(observations(), Records([result, moved], COVERAGE, **grant))

    assert references(snapshot) == []


def test_editing_a_snapshot_does_not_rewrite_the_history(result):
    source = Records([result], COVERAGE, scopes=["patient/*.rs"])
    snapshot, receipt = query(observations(), source)

    snapshot["items"][0]["content"]["subject"]["reference"] = "Patient/edited"

    assert query(observations(), source)[1]["snapshotDigest"] == receipt["snapshotDigest"]


def test_source_without_projections_refuses_a_projection(result):
    source = Records([result], COVERAGE, scopes=["patient/*.rs"])

    with pytest.raises(ValueError, match="Unknown projection"):
        query(observations({**REQUEST, "projection": {"id": "status", "version": "2"}}), source)


def test_receipt_names_the_projection_the_source_applied(result):
    held = {"status": {"version": "2", "fields": ["resourceType", "id", "status"]}}
    source = Records([result], COVERAGE, projections=held, scopes=["patient/*.rs"])
    applied = {"id": "status", "version": "2"}

    snapshot, receipt = query(observations({**REQUEST, "projection": applied}), source)

    assert set(snapshot["items"][0]["content"]) == {"resourceType", "id", "status"}
    assert receipt["projection"] == applied


def test_projection_version_the_source_does_not_hold_is_refused(result):
    held = {"status": {"version": "2", "fields": ["resourceType", "id", "status"]}}
    source = Records([result], COVERAGE, projections=held, scopes=["patient/*.rs"])

    with pytest.raises(ValueError, match="Unknown projection"):
        query(observations({**REQUEST, "projection": {"id": "status", "version": "1"}}), source)


def test_document_without_a_period_is_placed_by_its_date(imaging):
    summary = imaging["DocumentReference/discharge-summary", "1"]
    assert "period" not in summary
    window = {"start": summary["date"], "end": "2026-01-01T17:00:00Z"}

    source = Records([summary], COVERAGE, scopes=["patient/*.rs"])
    snapshot, _ = query({**REQUEST, "validTime": window}, source)

    assert references(snapshot) == ["DocumentReference/discharge-summary"]
    # An open period is not replaced by the date the document was written.
    summary["period"] = {"start": "2026-01-02T00:00:00Z"}
    assert query({**REQUEST, "validTime": window}, source)[0]["items"] == []


def test_server_answers_a_clinical_window_over_studies_and_documents(imaging, server):
    study = imaging["ImagingStudy/chest-ct", "1"]
    documents = [
        imaging["DocumentReference/chest-ct-report-document", "1"],
        imaging["DocumentReference/discharge-summary", "1"],
    ]
    request = {
        **REQUEST,
        "types": ["ImagingStudy", "DocumentReference"],
        "validTime": {"start": "2026-01-01T09:00:00Z", "end": "2026-01-01T16:00:00Z"},
    }
    study_pages, document_pages = (
        one_page("ImagingStudy", study),
        one_page("DocumentReference", *documents),
    )
    source = server(
        ("/metadata", capability("ImagingStudy", "DocumentReference"), None),
        study_pages[0],
        document_pages[0],
        study_pages[1],
        document_pages[1],
    )

    snapshot, _ = query(request, source)

    # The discharge summary is dated at the end of the window, which is excluded.
    assert references(snapshot) == [
        "ImagingStudy/chest-ct",
        "DocumentReference/chest-ct-report-document",
    ]


def test_server_reads_every_page_of_a_stable_history(result, server):
    amended = {
        **deepcopy(result),
        "status": "amended",
        "meta": {"lastUpdated": "2026-01-01T11:30:00Z", "versionId": "2"},
    }
    tag = 'W/"2"'
    first = httpx.Response(
        200,
        json=bundle(amended, total=2, next_url=BASE + "?_getpages=synthetic"),
        headers={"ETag": tag},
    )
    source = server(
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", first, None),
        ("?_getpages=synthetic", bundle(result, total=2), None),
        ("/Observation/_history?_count=1", httpx.Response(304), tag),
    )

    snapshot, receipt = query(observations(), source)

    assert [(item["version"], item["content"]["status"]) for item in snapshot["items"]] == [
        ("2", "amended")
    ]
    assert receipt["coverage"]["source"] == SOURCE


def test_server_cut_limits_the_declared_coverage(result, server):
    early = "2026-01-02T00:00:00Z"
    pages = [
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", bundle(result, cut=early), None),
        ("/Observation/_history?_count=1", bundle(result), None),
    ]

    _, receipt = query(observations({**REQUEST, "asOf": early}), server(*pages))
    assert receipt["coverage"]["cut"] == early
    with pytest.raises(HistoryUnavailable):
        query(observations(), server(*pages))


def test_server_takes_the_cut_of_an_empty_history_from_the_http_date(server):
    empty = httpx.Response(
        200, json=bundle(cut=None), headers={"Date": "Sun, 04 Jan 2026 00:00:00 GMT"}
    )
    source = server(
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", empty, None),
        ("/Observation/_history?_count=1", bundle(), None),
    )

    assert query(observations(), source)[0]["items"] == []


@pytest.mark.parametrize(
    "request_data,coverage",
    [
        (REQUEST, COVERAGE),
        (observations(), None),
        (observations(), {**COVERAGE, "subject": "Patient/other"}),
        (observations(), {**COVERAGE, "cut": "2026-01-01T10:00:00Z"}),
        (observations(), {**COVERAGE, "types": ["ServiceRequest"]}),
    ],
    ids=["no-types", "no-coverage", "other-subject", "early-cut", "other-types"],
)
def test_server_refuses_before_any_http_call(server, request_data, coverage):
    with pytest.raises(HistoryUnavailable):
        query(request_data, server(coverage=coverage))


@pytest.mark.parametrize(
    "settings",
    [{"fhir_version": "4.0.1"}, {"versioning": "no-version"}, {"history": False}],
)
def test_server_refuses_a_source_without_versioned_r5_history(server, settings):
    source = server(("/metadata", capability("Observation", **settings), None))

    with pytest.raises(HistoryUnavailable):
        query(observations(), source)


def test_server_refuses_a_source_other_than_the_declared_one(server):
    source = server(
        ("/metadata", capability("Observation"), None),
        coverage={**COVERAGE, "source": "Another server"},
    )

    with pytest.raises(HistoryUnavailable, match="does not match"):
        query(observations(), source)


@pytest.mark.parametrize("change", ["head", "total", "etag"])
def test_server_refuses_a_history_that_changed_while_paging(result, server, change):
    current = deepcopy(result)
    if change == "head":
        current["meta"]["lastUpdated"] = "2026-01-01T11:30:00Z"
    tag = 'W/"initial"'
    source = server(
        ("/metadata", capability("Observation"), None),
        (
            "/Observation/_history?_count=2",
            httpx.Response(200, json=bundle(result), headers={"ETag": tag}),
            None,
        ),
        (
            "/Observation/_history?_count=1",
            httpx.Response(
                200,
                json=bundle(current, total=2 if change == "total" else 1),
                headers={"ETag": 'W/"changed"' if change == "etag" else tag},
            ),
            tag,
        ),
    )

    with pytest.raises(HistoryUnavailable, match="changed during pagination"):
        query(observations(), source)


@pytest.mark.parametrize(
    "change,message",
    [
        ("total", "count changed"),
        ("loop", "repeated a history page"),
        ("origin", "invalid history page link"),
    ],
)
def test_server_refuses_inconsistent_pagination(result, server, change, message):
    path = "/Observation/_history?_count=2"
    link = {
        "total": BASE + "?_getpages=synthetic",
        "loop": BASE + path,
        "origin": "https://other.example.test/fhir?_getpages=synthetic",
    }[change]
    responses = [
        ("/metadata", capability("Observation"), None),
        (path, bundle(result, total=2, next_url=link), None),
    ]
    if change == "total":
        responses.append(("?_getpages=synthetic", bundle(result), None))

    with pytest.raises(HistoryUnavailable, match=message):
        query(observations(), server(*responses))


@pytest.mark.parametrize(
    "version,total,message",
    [("2", 1, "missing or repeated versions"), ("1", 2, "count does not match")],
)
def test_server_refuses_a_truncated_history(result, server, version, total, message):
    result["meta"]["versionId"] = version
    source = server(
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", bundle(result, total=total), None),
    )

    with pytest.raises(HistoryUnavailable, match=message):
        query(observations(), source)


def test_server_refuses_a_history_without_a_server_cut(result, server):
    source = server(
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", bundle(result, cut=None), None),
    )

    with pytest.raises(HistoryUnavailable):
        query(observations(), source)


def test_server_withdraws_a_deleted_version_only_at_a_recorded_instant(result, server):
    deleted_at = "2026-01-01T11:15:00Z"
    deletion = {
        "request": {"method": "DELETE", "url": "Observation/lab-result/_history/2"},
        "response": {"lastModified": deleted_at},
    }
    history = bundle(result, total=2)
    history["entry"].insert(0, deletion)
    pages = (
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", history, None),
        ("/Observation/_history?_count=1", {**history, "entry": [deletion]}, None),
    )

    assert query(observations({**REQUEST, "asOf": deleted_at}), server(*pages))[0]["items"] == []
    # A grant bound to the patient still sees the deletion, which names no subject.
    bound = server(*pages, claims={"patient": "Patient/example"})
    assert query(observations({**REQUEST, "asOf": deleted_at}), bound)[0]["items"] == []
    del deletion["response"]["lastModified"]
    with pytest.raises(HistoryUnavailable):
        query(observations(), server(*pages[:2]))


def test_server_credentials_stay_out_of_errors_and_logs(server, caplog):
    secret = "synthetic-fhir-token"
    source = server(
        ("/metadata", httpx.Response(403, text=f"Authorization: Bearer {secret}"), None),
        headers={"Authorization": f"Bearer {secret}"},
    )
    caplog.set_level("DEBUG")

    with pytest.raises(HistoryUnavailable) as refusal:
        query(observations(), source)

    for output in (str(refusal.value), caplog.text):
        assert secret not in output
        assert "authorization" not in output.lower()


PRELIMINARY, FINAL, SIGNED = (
    b"%PDF-1.4 synthetic preliminary report",
    b"%PDF-1.4 synthetic final report",
    b"%PDF-1.4 synthetic signed report",
)
DISCHARGE, RELEASE = "2026-01-01T16:00:00Z", "2026-01-02T08:00:00Z"


def inline(data, media_type="application/pdf"):
    return {"contentType": media_type, "data": b64encode(data).decode("ascii")}


def digest(data):
    return sha256(data).hexdigest()


@pytest.fixture
def filed(imaging):
    """The imaging history, with a file on each report version and on its document."""
    imaging["DiagnosticReport/chest-ct-report", "1"]["presentedForm"] = [inline(PRELIMINARY)]
    imaging["DiagnosticReport/chest-ct-report", "2"]["presentedForm"] = [inline(FINAL)]
    imaging["DocumentReference/chest-ct-report-document", "1"]["content"] = [
        {"attachment": {**inline(SIGNED), "title": "Signed report"}}
    ]
    return imaging


def records(filed, **grant):
    return Records(list(filed.values()), COVERAGE, scopes=["patient/*.rs"], **grant)


def at(as_of):
    return {**REQUEST, "asOf": as_of}


def test_profile_describes_each_file_and_keeps_its_bytes_out_of_the_item(filed):
    report = to_item(filed["DiagnosticReport/chest-ct-report", "2"])
    document = to_item(filed["DocumentReference/chest-ct-report-document", "1"])

    assert report["attachments"] == [
        {"mediaType": "application/pdf", "size": len(FINAL), "digest": digest(FINAL)}
    ]
    assert report["content"]["presentedForm"] == [{"contentType": "application/pdf"}]
    assert document["attachments"][0]["digest"] == digest(SIGNED)
    assert document["content"]["content"] == [
        {"attachment": {"contentType": "application/pdf", "title": "Signed report"}}
    ]
    # The resource handed in keeps its bytes.
    assert "data" in filed["DiagnosticReport/chest-ct-report", "2"]["presentedForm"][0]


def test_file_encoded_across_lines_is_described_like_any_other(filed):
    report = filed["DiagnosticReport/chest-ct-report", "2"]
    encoded = report["presentedForm"][0]["data"]
    report["presentedForm"][0]["data"] = f"{encoded[:8]}\r\n{encoded[8:]}\n"

    item = to_item(report)

    assert item["attachments"][0]["digest"] == digest(FINAL)
    assert "data" not in item["content"]["presentedForm"][0]


def test_file_held_elsewhere_is_not_described(filed):
    report = filed["DiagnosticReport/chest-ct-report", "2"]
    report["presentedForm"] = [{"contentType": "application/pdf", "url": "Binary/final-report"}]

    item = to_item(report)

    assert "attachments" not in item
    assert item["content"] == report


def test_snapshot_never_carries_the_bytes_of_a_file(filed):
    snapshot, _ = query(at(RELEASE), records(filed))

    payload = json.dumps(snapshot)
    assert digest(FINAL) in payload
    for data in (PRELIMINARY, FINAL, SIGNED):
        assert inline(data)["data"] not in payload


def test_final_report_file_is_not_readable_at_discharge(filed):
    source = records(filed)

    assert read(at(DISCHARGE), source, digest(PRELIMINARY)) == PRELIMINARY
    assert read(at(RELEASE), source, digest(FINAL)) == FINAL
    refusals = []
    for request, wanted in [
        (at(DISCHARGE), digest(FINAL)),
        (at(RELEASE), digest(PRELIMINARY)),
        (at(RELEASE), "0" * 64),
    ]:
        with pytest.raises(NotFound) as refusal:
            read(request, source, wanted)
        refusals.append(str(refusal.value))
    assert len(set(refusals)) == 1


def test_file_of_a_record_the_caller_may_not_read_is_not_found(filed):
    report = filed["DiagnosticReport/chest-ct-report", "2"]
    report["meta"]["security"] = [{"code": "R"}]

    with pytest.raises(NotFound):
        read(at(RELEASE), records(filed), digest(FINAL))
    cleared = records(filed, claims={"allowed_security_labels": ["R"]})
    assert read(at(RELEASE), cleared, digest(FINAL)) == FINAL


def test_file_of_a_retracted_record_is_not_found(filed):
    document = filed["DocumentReference/chest-ct-report-document", "1"]
    retraction = deepcopy(document) | {"status": "entered-in-error"}
    retraction["meta"] = {"versionId": "2", "lastUpdated": "2026-01-03T09:00:00Z"}
    filed["DocumentReference/chest-ct-report-document", "2"] = retraction
    source = records(filed)

    assert read(at(RELEASE), source, digest(SIGNED)) == SIGNED
    with pytest.raises(NotFound):
        read(at("2026-01-03T09:00:00Z"), source, digest(SIGNED))


def test_projection_that_drops_the_files_element_drops_the_files(filed):
    kept = {"resourceType", "id", "meta", "status", "subject", "presentedForm"}
    projections = {
        "with-files": {"version": "1", "fields": sorted(kept)},
        "without-files": {"version": "1", "fields": sorted(kept - {"presentedForm"})},
    }
    source = records(filed, projections=projections)

    def asked(name):
        projection = {"id": name, "version": "1"}
        return {**at(RELEASE), "types": ["DiagnosticReport"], "projection": projection}

    assert read(asked("with-files"), source, digest(FINAL)) == FINAL
    snapshot, _ = query(asked("without-files"), source)
    assert "attachments" not in snapshot["items"][0]
    with pytest.raises(NotFound):
        read(asked("without-files"), source, digest(FINAL))


def test_changing_a_file_changes_the_item_and_snapshot_digests(filed):
    _, before = query(at(RELEASE), records(filed))
    filed["DiagnosticReport/chest-ct-report", "2"]["presentedForm"] = [inline(SIGNED)]
    _, after = query(at(RELEASE), records(filed))

    changed = [a["reference"] for a, b in zip(before["items"], after["items"]) if a != b]
    assert changed == ["DiagnosticReport/chest-ct-report"]
    assert before["snapshotDigest"] != after["snapshotDigest"]


def test_server_reads_a_file_again_from_the_server(filed, server):
    report = filed["DiagnosticReport/chest-ct-report", "1"]
    request = {**at(DISCHARGE), "types": ["DiagnosticReport"]}
    metadata = ("/metadata", capability("DiagnosticReport"), None)
    history = [metadata, *one_page("DiagnosticReport", report)]
    # A read selects, then looks for the file in each type that holds files.
    source = server(*history, metadata, *history, *history)

    assert read(request, source, digest(PRELIMINARY)) == PRELIMINARY
    with pytest.raises(NotFound):
        read({**request, "asOf": "2026-01-01T09:30:00Z"}, source, digest(PRELIMINARY))
