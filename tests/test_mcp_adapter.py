import json
import time
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from jsonschema import Draft202012Validator
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.shared.memory import create_client_server_memory_streams

from csp.adapters.mcp import (
    TOOL_NAME,
    InMemoryHistoryStore,
    StaticTokenVerifier,
    create_http_app,
    create_mcp_server,
)
from csp.core.as_of import query
from csp.core.receipt import build_receipt

ROOT = Path(__file__).resolve().parents[1]
ISSUER_URL = "https://auth.example.test"
RESOURCE_SERVER_URL = "https://csp.example.test/mcp"


class RecordingBackend:
    """Wraps a HistoryBackend to verify no client bearer token is forwarded."""

    def __init__(self, inner: InMemoryHistoryStore) -> None:
        self._inner = inner
        self.calls: list[tuple[str, set[str] | None]] = []

    def load_history(
        self,
        patient: str,
        *,
        resource_types: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        self.calls.append((patient, resource_types))
        return self._inner.load_history(patient, resource_types=resource_types)


def _schema_validator(name: str) -> Draft202012Validator:
    schema = json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


@pytest.fixture
def lab_fixture():
    cases = json.loads((ROOT / "examples/lab.json").read_text(encoding="utf-8"))
    before = deepcopy(cases["beforeRelease"]["request"])
    released = deepcopy(cases["atRelease"]["request"])
    at_collection = {**deepcopy(before), "asOf": "2026-01-01T09:00:00Z"}

    order, result = [
        deepcopy(item["resource"]) for item in cases["atRelease"]["snapshot"]["evidence"]
    ]
    order["occurrenceDateTime"] = "2026-01-01T09:00:00Z"
    order["meta"]["lastUpdated"] = "2026-01-01T08:55:00Z"
    result["meta"]["lastUpdated"] = result["issued"]

    coverage = {
        **deepcopy(cases["atRelease"]["receipt"]["coverage"]),
        "patient": released["patient"],
    }
    return {
        "at_collection": at_collection,
        "before_release": before,
        "at_release": released,
        "resources": [order, result],
        "coverage": coverage,
    }


@pytest.fixture
def synthetic_tokens():
    future = int(time.time()) + 3600
    past = int(time.time()) - 60
    return {
        "valid-token": AccessToken(
            token="valid-token",
            client_id="agent-client",
            scopes=["patient/ServiceRequest.rs", "patient/Observation.rs"],
            expires_at=future,
            resource=RESOURCE_SERVER_URL,
            claims={"patient": "Patient/example", "purposes": ["TREAT"]},
        ),
        "wrong-audience-token": AccessToken(
            token="wrong-audience-token",
            client_id="agent-client",
            scopes=["patient/ServiceRequest.rs", "patient/Observation.rs"],
            expires_at=future,
            resource="https://other-server.example.test/mcp",
            claims={"patient": "Patient/example", "purposes": ["TREAT"]},
        ),
        "expired-token": AccessToken(
            token="expired-token",
            client_id="agent-client",
            scopes=["patient/ServiceRequest.rs", "patient/Observation.rs"],
            expires_at=past,
            resource=RESOURCE_SERVER_URL,
            claims={"patient": "Patient/example", "purposes": ["TREAT"]},
        ),
    }


@asynccontextmanager
async def _http_mcp_session(app, bearer_token: str):
    headers = {"Authorization": f"Bearer {bearer_token}"}
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            headers=headers,
        ) as http_client,
        streamable_http_client(
            RESOURCE_SERVER_URL,
            http_client=http_client,
        ) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        yield session


def test_exposes_single_read_only_tool(lab_fixture, synthetic_tokens):
    backend = InMemoryHistoryStore(lab_fixture["resources"], lab_fixture["coverage"])
    app = create_http_app(
        backend,
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )

    async def run():
        async with _http_mcp_session(app, "valid-token") as session:
            result = await session.list_tools()
            assert len(result.tools) == 1
            tool = result.tools[0]
            assert tool.name == TOOL_NAME
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is True
            assert tool.annotations.destructive_hint is False
            assert tool.input_schema["additionalProperties"] is False
            assert set(tool.input_schema["required"]) == {
                "version",
                "patient",
                "asOf",
                "purposeOfUse",
                "projection",
            }
            assert tool.input_schema["properties"]["projection"]["properties"][
                "deidentification"
            ] == {"const": "none"}

    anyio.run(run)


@pytest.mark.parametrize(
    ("case_key", "expected_refs"),
    [
        ("at_collection", ["ServiceRequest/lab-order"]),
        ("before_release", ["ServiceRequest/lab-order"]),
        ("at_release", ["ServiceRequest/lab-order", "Observation/lab-result"]),
    ],
)
def test_lab_replay_matches_direct_library_snapshot_and_evidence_digest(
    lab_fixture,
    synthetic_tokens,
    case_key,
    expected_refs,
):
    request = lab_fixture[case_key]
    resources = lab_fixture["resources"]
    coverage = lab_fixture["coverage"]

    direct_snapshot = query(request, resources, coverage=coverage)
    direct_bytes = json.dumps(direct_snapshot, separators=(",", ":")).encode("utf-8")
    receipt_coverage = {key: value for key, value in coverage.items() if key != "patient"}
    direct_receipt = build_receipt(
        direct_bytes,
        direct_bytes,
        policy={"historical": "1", "current": "1"},
        projection={
            "id": request["projection"]["id"],
            "version": request["projection"]["version"],
        },
        coverage=receipt_coverage,
        delivery={
            "mediaType": "application/json",
            "stage": "mcp-tool-result",
            "truncated": False,
        },
    )

    backend = InMemoryHistoryStore(resources, coverage)
    app = create_http_app(
        backend,
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )

    async def run():
        async with _http_mcp_session(app, "valid-token") as session:
            result = await session.call_tool(TOOL_NAME, request)
            assert result.is_error is False
            payload = result.structured_content
            assert payload == json.loads(result.content[0].text)
            snapshot = payload["snapshot"]
            receipt = payload["receipt"]

            _schema_validator("snapshot").validate(snapshot)
            _schema_validator("receipt").validate(receipt)

            assert [item["reference"] for item in snapshot["evidence"]] == expected_refs
            assert snapshot == direct_snapshot
            assert receipt["evidenceDigest"] == direct_receipt["evidenceDigest"]
            assert receipt["artifacts"] == direct_receipt["artifacts"]

    anyio.run(run)


@pytest.mark.parametrize(
    "auth_header",
    [
        None,
        "Bearer unknown-token",
        "Bearer wrong-audience-token",
        "Bearer expired-token",
    ],
)
def test_http_rejects_missing_invalid_expired_or_wrong_audience_token(
    lab_fixture,
    synthetic_tokens,
    auth_header,
):
    backend = RecordingBackend(
        InMemoryHistoryStore(lab_fixture["resources"], lab_fixture["coverage"])
    )
    app = create_http_app(
        backend,
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )

    async def run():
        headers = {"Accept": "application/json"}
        if auth_header is not None:
            headers["Authorization"] = auth_header
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
            ) as http_client,
        ):
            response = await http_client.post(
                RESOURCE_SERVER_URL,
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert response.status_code == 401
            assert backend.calls == []

    anyio.run(run)


def test_tool_handler_rejects_wrong_audience_in_memory(lab_fixture, synthetic_tokens):
    backend = RecordingBackend(
        InMemoryHistoryStore(lab_fixture["resources"], lab_fixture["coverage"])
    )
    server = create_mcp_server(backend, resource_server_url=RESOURCE_SERVER_URL)

    async def run():
        async with (
            create_client_server_memory_streams() as (client_streams, server_streams),
            anyio.create_task_group() as tg,
        ):
            tg.start_soon(
                server.run,
                server_streams[0],
                server_streams[1],
                server.create_initialization_options(),
            )
            async with ClientSession(client_streams[0], client_streams[1]) as session:
                await session.initialize()
                ctx_token = auth_context_var.set(
                    AuthenticatedUser(synthetic_tokens["wrong-audience-token"])
                )
                try:
                    result = await session.call_tool(TOOL_NAME, lab_fixture["at_release"])
                finally:
                    auth_context_var.reset(ctx_token)
                assert result.is_error is True
                assert result.structured_content["code"] == "unauthorized"
                assert backend.calls == []
            tg.cancel_scope.cancel()

    anyio.run(run)


def test_client_bearer_token_is_never_passed_to_backend(lab_fixture, synthetic_tokens):
    backend = RecordingBackend(
        InMemoryHistoryStore(lab_fixture["resources"], lab_fixture["coverage"])
    )
    app = create_http_app(
        backend,
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )

    async def run():
        async with _http_mcp_session(app, "valid-token") as session:
            result = await session.call_tool(TOOL_NAME, lab_fixture["at_release"])
            assert result.is_error is False
            assert backend.calls == [("Patient/example", {"ServiceRequest", "Observation"})]
            assert "valid-token" not in repr(backend.calls)

    anyio.run(run)


@pytest.mark.parametrize(
    "mutator",
    [
        lambda req: req.pop("purposeOfUse"),
        lambda req: req.pop("projection"),
        lambda req: req.pop("asOf"),
        lambda req: req.pop("patient"),
        lambda req: req.pop("version"),
        lambda req: req["projection"].pop("deidentification"),
        lambda req: req["projection"].update(deidentification="year"),
    ],
    ids=[
        "missing-purposeOfUse",
        "missing-projection",
        "missing-asOf",
        "missing-patient",
        "missing-version",
        "missing-deidentification",
        "unsupported-deidentification",
    ],
)
def test_rejects_missing_or_invalid_required_request_fields(
    lab_fixture,
    synthetic_tokens,
    mutator,
):
    request = deepcopy(lab_fixture["at_release"])
    mutator(request)
    backend = RecordingBackend(
        InMemoryHistoryStore(lab_fixture["resources"], lab_fixture["coverage"])
    )
    app = create_http_app(
        backend,
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )

    async def run():
        async with _http_mcp_session(app, "valid-token") as session:
            result = await session.call_tool(TOOL_NAME, request)
            assert result.is_error is True
            assert result.structured_content["code"] == "invalidRequest"
            assert backend.calls == []

    anyio.run(run)


@pytest.mark.parametrize(
    "extra_arg",
    [
        {"breakGlass": True},
        {"break_glass": True},
        {"emergencyAccess": True},
    ],
)
def test_break_glass_cannot_be_triggered_by_tool_arguments(
    lab_fixture,
    synthetic_tokens,
    extra_arg,
):
    request = {**deepcopy(lab_fixture["at_release"]), **extra_arg}
    backend = RecordingBackend(
        InMemoryHistoryStore(lab_fixture["resources"], lab_fixture["coverage"])
    )
    app = create_http_app(
        backend,
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )

    async def run():
        async with _http_mcp_session(app, "valid-token") as session:
            result = await session.call_tool(TOOL_NAME, request)
            assert result.is_error is True
            assert result.structured_content["code"] == "invalidRequest"
            assert backend.calls == []

    anyio.run(run)


def test_exclusions_do_not_reveal_existence_or_count(lab_fixture, synthetic_tokens):
    restricted_report = {
        "resourceType": "DiagnosticReport",
        "id": "restricted-report",
        "meta": {"versionId": "1", "lastUpdated": "2026-01-01T11:00:00Z"},
        "status": "final",
        "code": {"text": "Synthetic restricted report"},
        "subject": {"reference": "Patient/example"},
        "effectiveDateTime": "2026-01-01T09:00:00Z",
    }
    other_patient_obs = {
        "resourceType": "Observation",
        "id": "other-patient-result",
        "meta": {"versionId": "1", "lastUpdated": "2026-01-01T11:00:00Z"},
        "status": "final",
        "code": {"text": "Hemoglobin"},
        "subject": {"reference": "Patient/other"},
        "effectiveDateTime": "2026-01-01T09:00:00Z",
        "issued": "2026-01-01T11:00:00Z",
    }
    unknown_label_obs = {
        "resourceType": "Observation",
        "id": "secret-labeled-result",
        "meta": {
            "versionId": "1",
            "lastUpdated": "2026-01-01T11:00:00Z",
            "security": [{"code": "R"}],
        },
        "status": "final",
        "code": {"text": "Hemoglobin"},
        "subject": {"reference": "Patient/example"},
        "effectiveDateTime": "2026-01-01T09:00:00Z",
        "issued": "2026-01-01T11:00:00Z",
    }

    with_excluded = create_http_app(
        InMemoryHistoryStore(
            [
                *lab_fixture["resources"],
                restricted_report,
                other_patient_obs,
                unknown_label_obs,
            ],
            lab_fixture["coverage"],
        ),
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )
    without_excluded = create_http_app(
        InMemoryHistoryStore(lab_fixture["resources"], lab_fixture["coverage"]),
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )

    async def run():
        async with _http_mcp_session(with_excluded, "valid-token") as session_a:
            res_a = await session_a.call_tool(TOOL_NAME, lab_fixture["at_release"])
        async with _http_mcp_session(without_excluded, "valid-token") as session_b:
            res_b = await session_b.call_tool(TOOL_NAME, lab_fixture["at_release"])

        assert res_a.is_error is False
        assert res_a.structured_content == res_b.structured_content
        assert res_a.content[0].text == res_b.content[0].text
        for hidden_id in ("restricted-report", "other-patient-result", "secret-labeled-result"):
            assert hidden_id not in res_a.content[0].text

    anyio.run(run)


@pytest.mark.parametrize(
    "coverage",
    [
        None,
        "stale",
    ],
)
def test_refusal_path_returns_history_unavailable(lab_fixture, synthetic_tokens, coverage):
    manifest = (
        None
        if coverage is None
        else {**lab_fixture["coverage"], "cut": lab_fixture["before_release"]["asOf"]}
    )
    app = create_http_app(
        InMemoryHistoryStore(lab_fixture["resources"], manifest),
        token_verifier=StaticTokenVerifier(synthetic_tokens),
        issuer_url=ISSUER_URL,
        resource_server_url=RESOURCE_SERVER_URL,
    )

    async def run():
        async with _http_mcp_session(app, "valid-token") as session:
            result = await session.call_tool(TOOL_NAME, lab_fixture["at_release"])
            assert result.is_error is True
            assert result.structured_content == {"code": "historyUnavailable"}
            assert json.loads(result.content[0].text) == {"code": "historyUnavailable"}

    anyio.run(run)
