import os
import subprocess
import time
from datetime import timedelta
from email.utils import parsedate_to_datetime

import httpx
import pytest

from csp import query
from csp.fhir import Records, Server
from tests.test_fhir import PURPOSE, resources

pytestmark = pytest.mark.skipif(
    os.environ.get("CSP_RUN_HAPI_INTEGRATION") != "1" and not os.environ.get("HAPI_FHIR_BASE_URL"),
    reason="Set CSP_RUN_HAPI_INTEGRATION=1 or HAPI_FHIR_BASE_URL for a disposable HAPI R5 server",
)


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def hapi_url():
    if base_url := os.environ.get("HAPI_FHIR_BASE_URL"):
        yield base_url
        return
    container = docker(
        "run",
        "--rm",
        "-d",
        "-p",
        "127.0.0.1::8080",
        "-e",
        "hapi.fhir.fhir_version=R5",
        "hapiproject/hapi:latest",
    )
    try:
        yield f"http://{docker('port', container, '8080/tcp')}/fhir"
    finally:
        docker("rm", "-f", container)


def wait_for_clock(client, not_before=None):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            response = client.get("metadata", timeout=2)
            if response.is_success:
                assert response.json()["fhirVersion"].startswith("5.")
                clock = parsedate_to_datetime(response.headers["Date"])
                if not_before is None or clock >= not_before:
                    return clock
        except httpx.TransportError:
            pass
        time.sleep(0.5)
    pytest.fail("HAPI R5 did not reach the expected server time")


def seed(client, resource):
    path = f"{resource['resourceType']}/{resource['id']}"
    response = client.put(path, json=resource, headers={"Content-Type": "application/fhir+json"})
    assert response.status_code == 201, response.text
    return response.json()


def test_server_replay_matches_the_same_versions_held_in_memory(hapi_url):
    lab = resources("lab")
    order, result = lab["ServiceRequest/lab-order", "1"], lab["Observation/lab-result", "1"]
    with httpx.Client(base_url=hapi_url, headers={"Accept": "application/fhir+json"}) as client:
        wait_for_clock(client)
        for kind in ("Patient", "ServiceRequest", "Observation"):
            response = client.get(f"{kind}/_history")
            assert response.is_success and response.json()["total"] == 0, (
                "Integration tests require an empty disposable store"
            )
        seed(client, {"resourceType": "Patient", "id": "example"})
        clinical_time = wait_for_clock(client)
        first_cut = clinical_time + timedelta(seconds=4)
        release = first_cut + timedelta(seconds=2)
        order["occurrenceDateTime"] = result["effectiveDateTime"] = clinical_time.isoformat()
        result["issued"] = release.isoformat()
        for resource in (order, result):
            del resource["meta"]
        versions = [seed(client, order), seed(client, result)]
        server_cut = wait_for_clock(client, release)
        window = {
            "start": (clinical_time - timedelta(seconds=1)).isoformat(),
            "end": (release + timedelta(seconds=1)).isoformat(),
        }
        coverage = {"cut": server_cut.isoformat(), "subject": "Patient/example", "window": window}
        grant = {"scopes": ["patient/*.rs"]}
        server = Server(hapi_url, coverage, client=client, page_size=1, **grant)

        for cutoff, expected in (
            (first_cut, ["ServiceRequest/lab-order"]),
            (release, ["ServiceRequest/lab-order", "Observation/lab-result"]),
        ):
            request = {
                "asOf": cutoff.isoformat(),
                "subject": "Patient/example",
                "types": ["ServiceRequest", "Observation"],
                "validTime": window,
                "purposeOfUse": PURPOSE,
            }
            snapshot, receipt = query(request, server)
            held, _ = query(request, Records(versions, receipt["coverage"], **grant))
            assert snapshot == held
            assert [item["reference"] for item in snapshot["items"]] == expected
