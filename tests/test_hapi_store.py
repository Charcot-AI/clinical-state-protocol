from copy import deepcopy

import httpx
import pytest

from csp.core.as_of import HistoryUnavailable, query
from csp.stores.fhir import HapiHistoryStore
from tests import test_as_of

lab = test_as_of.lab

BASE = "https://fhir.example.test/fhir"
SOURCE = "Synthetic FHIR Server"
CUT = "2026-01-01T12:00:00Z"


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


def bundle(*resources, cut=CUT, total=None, next_url=None):
    result = {
        "resourceType": "Bundle",
        "type": "history",
        "total": len(resources) if total is None else total,
        "entry": [{"resource": resource} for resource in resources],
    }
    if cut is not None:
        result["timestamp"] = cut
    if next_url is not None:
        result["link"] = [{"relation": "next", "url": next_url}]
    return result


@pytest.fixture
def recorded():
    clients = []

    def make(*responses, page_size=2, headers=None):
        def respond(request):
            assert request.method == "GET"
            assert remaining, "Unexpected request"
            url, response, tag = remaining.pop(0)
            assert str(request.url) == BASE + url
            assert request.headers.get("If-None-Match") == tag
            if headers:
                assert request.headers["Authorization"] == headers["Authorization"]
            return (
                response
                if isinstance(response, httpx.Response)
                else httpx.Response(200, json=response)
            )

        remaining = list(responses)
        client = httpx.Client(transport=httpx.MockTransport(respond))
        clients.append((client, remaining))
        return HapiHistoryStore(BASE, client=client, page_size=page_size, headers=headers)

    yield make
    for client, remaining in clients:
        client.close()
        assert not remaining, "Not all recorded responses were used"


def test_lab_replay_matches_the_fixture_resolver(lab, recorded):
    before, released, versions, coverage = lab
    order, result = versions
    coverage = {key: value for key, value in coverage.items() if key != "source"}
    first_pages = [
        ("/metadata", capability("ServiceRequest", "Observation"), None),
        ("/ServiceRequest/_history?_count=2", bundle(order), None),
        ("/Observation/_history?_count=2", bundle(result), None),
        ("/ServiceRequest/_history?_count=1", bundle(order), None),
        ("/Observation/_history?_count=1", bundle(result), None),
    ]
    store = recorded(*first_pages, *first_pages)
    assert before["asOf"].endswith("T10:00:00Z")
    assert released["asOf"].endswith("T11:00:00Z")
    for request in (before, released):
        assert store.query(request, coverage=coverage) == query(
            request, versions, coverage={**coverage, "source": SOURCE}
        )


def observation_case(lab):
    _, request, versions, coverage = lab
    request = {**request, "filters": {"resourceTypes": ["Observation"]}}
    coverage = {**coverage, "source": SOURCE}
    return request, versions[1], coverage


def test_reads_all_pages_of_stable_history(lab, recorded):
    request, result, coverage = observation_case(lab)
    amended = {
        **deepcopy(result),
        "status": "amended",
        "meta": {"lastUpdated": "2026-01-01T11:30:00Z", "versionId": "2"},
    }
    tag = 'W/"2"'
    store = recorded(
        ("/metadata", capability("Observation"), None),
        (
            "/Observation/_history?_count=2",
            httpx.Response(
                200,
                json=bundle(amended, total=2, next_url=BASE + "?_getpages=synthetic"),
                headers={"ETag": tag},
            ),
            None,
        ),
        ("?_getpages=synthetic", bundle(result, total=2), None),
        ("/Observation/_history?_count=1", httpx.Response(304), tag),
    )
    assert store.query(request, coverage=coverage) == query(
        request, [amended, result], coverage=coverage
    )


def test_attested_empty_history_uses_http_date(lab, recorded):
    request, _, coverage = observation_case(lab)
    empty = httpx.Response(
        200, json=bundle(cut=None), headers={"Date": "Thu, 01 Jan 2026 12:00:00 GMT"}
    )
    store = recorded(
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", empty, None),
        ("/Observation/_history?_count=1", bundle(), None),
    )
    assert store.query(request, coverage=coverage)["evidence"] == []


@pytest.mark.parametrize(
    "override",
    [
        None,
        {"patient": "Patient/other"},
        {"channel": ""},
        {"cut": "2026-01-01T10:00:00Z"},
        {"resourceTypes": ["ServiceRequest"]},
    ],
)
def test_refuses_missing_or_unusable_attestation_before_http(lab, recorded, override):
    request, _, coverage = observation_case(lab)
    with pytest.raises(HistoryUnavailable) as error:
        recorded().query(request, coverage=None if override is None else {**coverage, **override})
    assert error.value.code == "historyUnavailable"


def test_refuses_unbounded_types_before_http(lab, recorded):
    request, _, coverage = observation_case(lab)
    with pytest.raises(HistoryUnavailable):
        recorded().query({**request, "filters": {"resourceTypes": []}}, coverage=coverage)


@pytest.mark.parametrize(
    "settings",
    [
        {"fhir_version": "4.0.1"},
        {"versioning": "no-version"},
        {"history": False},
    ],
)
def test_refuses_unsupported_history(lab, recorded, settings):
    request, _, coverage = observation_case(lab)
    store = recorded(("/metadata", capability("Observation", **settings), None))
    with pytest.raises(HistoryUnavailable):
        store.query(request, coverage=coverage)


def test_refuses_mismatched_source(lab, recorded):
    request, _, coverage = observation_case(lab)
    store = recorded(("/metadata", capability("Observation"), None))
    with pytest.raises(HistoryUnavailable, match="source does not match"):
        store.query(request, coverage={**coverage, "source": "Another server"})


@pytest.mark.parametrize("change", ["head", "total", "etag"])
def test_refuses_changed_source_on_recheck(lab, recorded, change):
    request, result, coverage = observation_case(lab)
    current = deepcopy(result)
    if change == "head":
        current["meta"]["versionId"] = "2"
    tag = 'W/"initial"'
    store = recorded(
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
        store.query(request, coverage=coverage)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("total", "count changed"),
        ("loop", "repeated a history page"),
        ("origin", "invalid history page link"),
    ],
)
def test_refuses_inconsistent_pagination(lab, recorded, change, message):
    request, result, coverage = observation_case(lab)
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
        recorded(*responses).query(request, coverage=coverage)


@pytest.mark.parametrize(
    ("version", "total", "message"),
    [("2", 1, "missing or repeated versions"), ("1", 2, "count does not match")],
)
def test_refuses_truncated_history(lab, recorded, version, total, message):
    request, result, coverage = observation_case(lab)
    result["meta"]["versionId"] = version
    store = recorded(
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", bundle(result, total=total), None),
    )
    with pytest.raises(HistoryUnavailable, match=message):
        store.query(request, coverage=coverage)


@pytest.mark.parametrize("cut", [None, "2026-01-01T10:00:00Z"])
def test_refuses_unproven_server_cut(lab, recorded, cut):
    request, result, coverage = observation_case(lab)
    responses = [
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", bundle(result, cut=cut), None),
    ]
    if cut:
        responses.append(("/Observation/_history?_count=1", bundle(result), None))
    with pytest.raises(HistoryUnavailable):
        recorded(*responses).query(request, coverage=coverage)


def test_applies_deletion_only_with_server_recorded_timestamp(lab, recorded):
    request, result, coverage = observation_case(lab)
    request = {**request, "asOf": "2026-01-01T11:15:00Z"}
    coverage = {**coverage, "cut": CUT}
    deletion = {
        "request": {"method": "DELETE", "url": "Observation/lab-result/_history/2"},
        "response": {"lastModified": request["asOf"]},
    }
    history = bundle(result, total=2)
    history["entry"].insert(0, deletion)
    head = {**history, "entry": [deletion]}
    runs = (
        ("/metadata", capability("Observation"), None),
        ("/Observation/_history?_count=2", history, None),
        ("/Observation/_history?_count=1", head, None),
    )
    assert recorded(*runs).query(request, coverage=coverage)["evidence"] == []
    del deletion["response"]["lastModified"]
    with pytest.raises(HistoryUnavailable):
        recorded(*runs[:2]).query(request, coverage=coverage)


def test_get_only_and_credentials_stay_out_of_logs_and_errors(lab, recorded, caplog):
    request, _, coverage = observation_case(lab)
    token = "synthetic-fhir-token"
    store = recorded(
        ("/metadata", httpx.Response(403, text=f"Authorization: Bearer {token}"), None),
        headers={"Authorization": f"Bearer {token}"},
    )
    caplog.set_level("DEBUG")
    with pytest.raises(HistoryUnavailable) as error:
        store.query(request, coverage=coverage)
    for output in (str(error.value), caplog.text):
        assert token not in output
        assert "authorization" not in output.lower()
