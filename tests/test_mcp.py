import json
from pathlib import Path

import anyio
import httpx2
import pytest

from conformance.runner import CASES, load_corpus
from csp import query
from csp.fhir import Records
from csp.mcp import TOOL_NAME, create_http_app, create_mcp_server
from tests.mcp_client import RESOURCE_SERVER_URL, call_tool, list_tools, token

ROOT = Path(__file__).resolve().parents[1]
LAB = load_corpus(CASES / "lab")
REQUEST = {
    "subject": "Patient/example",
    "purposeOfUse": {
        "system": "http://terminology.hl7.org/CodeSystem/v3-ActReason",
        "code": "TREAT",
    },
    "projection": {"id": "lab", "version": "1"},
    "asOf": "2026-01-01T11:00:00Z",
    "types": ["ServiceRequest", "Observation", "DiagnosticReport"],
}
RESOURCES = [item["content"] for item in LAB["history"]]
GRANT = {"patient": "Patient/example", "purposes": ["TREAT"]}


class Clinic:
    """Open a FHIR source for the bearer of a token, and remember who asked."""

    def __init__(self, resources=RESOURCES):
        self.resources = resources
        self.callers = []

    def __call__(self, access_token):
        self.callers.append(access_token)
        return Records(
            self.resources,
            LAB["source"]["coverage"],
            projections=LAB["source"]["access"]["projections"],
            scopes=access_token.scopes,
            claims=access_token.claims,
        )


def references(result):
    return [item["reference"] for item in result.structured_content["snapshot"]["items"]]


def test_exposes_one_read_only_tool():
    server = create_mcp_server(Clinic(), resource_server_url=RESOURCE_SERVER_URL)

    (tool,) = list_tools(server)

    assert tool.name == TOOL_NAME == "query_state"
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.destructive_hint is False
    assert "asOf" in tool.input_schema["properties"]


def test_tool_returns_the_snapshot_and_receipt_of_a_direct_query():
    clinic = Clinic()
    access_token = token(**GRANT)

    result = call_tool(clinic, REQUEST, access_token=access_token)
    snapshot, receipt = query(REQUEST, clinic(access_token))

    assert result.is_error is False
    assert result.structured_content["snapshot"] == snapshot
    assert json.loads(result.content[0].text) == result.structured_content
    delivered = result.structured_content["receipt"]
    assert delivered["snapshotDigest"] == receipt["snapshotDigest"]
    assert delivered["items"] == receipt["items"]
    assert delivered["delivery"]["stage"] == "mcp-tool-result"
    # The token grants orders and results, so the report is left out.
    assert references(result) == ["ServiceRequest/lab-order", "Observation/lab-result"]


@pytest.mark.parametrize(
    "access_token",
    [
        token(expires_in=-60, **GRANT),
        token(resource="https://other-server.example.test/mcp", **GRANT),
        token(resource=None, **GRANT),
    ],
    ids=["expired", "other-audience", "no-audience"],
)
def test_token_for_another_time_or_server_is_rejected_before_the_source(access_token):
    clinic = Clinic()

    result = call_tool(clinic, REQUEST, access_token=access_token)

    assert result.is_error is True
    assert result.structured_content["code"] == "unauthorized"
    assert clinic.callers == []


@pytest.mark.parametrize(
    "claims",
    [{**GRANT, "patient": "Patient/other"}, {**GRANT, "purposes": ["HRESCH"]}],
    ids=["other-patient", "other-purpose"],
)
def test_grant_for_another_patient_or_purpose_reads_nothing(claims):
    result = call_tool(Clinic(), REQUEST, access_token=token(**claims))

    assert references(result) == []


def test_what_the_caller_may_not_read_leaves_no_trace():
    result = RESOURCES[1]
    labeled = {
        **result,
        "id": "labeled-result",
        "meta": {**result["meta"], "security": [{"code": "R"}]},
    }
    other = {**result, "id": "other-patient-result", "subject": {"reference": "Patient/other"}}
    access_token = token(**GRANT)

    plain = call_tool(Clinic(), REQUEST, access_token=access_token)
    crowded = call_tool(Clinic([*RESOURCES, labeled, other]), REQUEST, access_token=access_token)
    cleared = call_tool(
        Clinic([*RESOURCES, labeled]),
        REQUEST,
        access_token=token(**GRANT, allowed_security_labels=["R"]),
    )

    assert crowded.structured_content == plain.structured_content
    assert "Observation/labeled-result" in references(cleared)


@pytest.mark.parametrize(
    "change",
    [{"breakGlass": True}, {"asOf": "2026-01-01"}, {"version": "0.1.0"}, {"types": []}],
    ids=["unknown-member", "cutoff-without-time", "other-version", "no-types"],
)
def test_invalid_request_is_rejected_before_the_source(change):
    clinic = Clinic()

    result = call_tool(clinic, {**REQUEST, **change}, access_token=token(**GRANT))

    assert result.is_error is True
    assert result.structured_content["code"] == "invalidRequest"
    assert clinic.callers == []


def test_refusal_says_nothing_but_its_code():
    request = {**REQUEST, "asOf": "2026-02-01T00:00:00Z"}

    result = call_tool(Clinic(), request, access_token=token(**GRANT))

    assert result.is_error is True
    assert result.structured_content == {"code": "historyUnavailable"}
    assert json.loads(result.content[0].text) == {"code": "historyUnavailable"}


class Issued:
    """Verify bearer tokens against the synthetic ones an issuer handed out."""

    def __init__(self, *tokens):
        self._tokens = {access_token.token: access_token for access_token in tokens}

    async def verify_token(self, bearer):
        return self._tokens.get(bearer)


@pytest.mark.parametrize(
    "header,status",
    [
        (None, 401),
        ("Bearer unknown-token", 401),
        ("Bearer other-audience", 401),
        ("Bearer valid-token", 200),
    ],
)
def test_http_transport_admits_only_a_token_issued_for_this_server(header, status):
    clinic = Clinic()
    other = token("other-audience", resource="https://other-server.example.test/mcp", **GRANT)
    app = create_http_app(
        clinic,
        token_verifier=Issued(token(**GRANT), other),
        issuer_url="https://auth.example.test",
        resource_server_url=RESOURCE_SERVER_URL,
    )
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": TOOL_NAME, "arguments": REQUEST},
    }

    async def post():
        headers = {"Accept": "application/json, text/event-stream"}
        if header is not None:
            headers["Authorization"] = header
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as client,
        ):
            return await client.post(RESOURCE_SERVER_URL, headers=headers, json=call)

    response = anyio.run(post)

    assert response.status_code == status
    assert len(clinic.callers) == (status == 200)
