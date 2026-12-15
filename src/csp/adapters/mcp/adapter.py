import json
from collections.abc import Collection, Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

from jsonschema import Draft202012Validator
from pydantic import AnyHttpUrl
from starlette.applications import Starlette

from csp.adapters.mcp.auth import authorize_resources, validate_access_token
from csp.core.as_of import HistoryUnavailable, query
from csp.core.receipt import build_receipt
from mcp import types
from mcp.server import ServerRequestContext
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings

TOOL_NAME = "query_clinical_state"
_SCHEMA_PATH = Path(__file__).resolve().parents[4] / "schemas" / "request.schema.json"
REQUEST_SCHEMA: dict[str, Any] = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
_REQUEST_VALIDATOR = Draft202012Validator(
    REQUEST_SCHEMA,
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)
_RECEIPT_COVERAGE_FIELDS = (
    "source",
    "channel",
    "cut",
    "window",
    "resourceTypes",
    "manifestVersion",
)
_DEFAULT_POLICY = {"historical": "1", "current": "1"}


class HistoryBackend(Protocol):
    """Read-only history source isolated from client bearer tokens."""

    def load_history(
        self,
        patient: str,
        *,
        resource_types: set[str] | None = None,
    ) -> tuple[Sequence[dict[str, Any]], dict[str, Any] | None]:
        """Return versioned FHIR resources and coverage manifest for a patient."""


class InMemoryHistoryStore:
    """In-memory history store backed by synthetic fixture resources."""

    def __init__(
        self,
        resources: Sequence[dict[str, Any]],
        coverage: dict[str, Any] | None,
    ) -> None:
        self._resources = [deepcopy(item) for item in resources]
        self._coverage = deepcopy(coverage) if coverage is not None else None

    def load_history(
        self,
        patient: str,
        *,
        resource_types: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        del patient, resource_types
        return (
            [deepcopy(item) for item in self._resources],
            deepcopy(self._coverage) if self._coverage is not None else None,
        )


def _json_result(payload: dict[str, Any], *, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, separators=(",", ":")))],
        structured_content=payload,
        is_error=is_error,
    )


def _project_snapshot(
    snapshot: dict[str, Any],
    allowed_fields: Collection[str],
) -> dict[str, Any]:
    fields = set(allowed_fields)
    projected = deepcopy(snapshot)
    for item in projected["evidence"]:
        item["resource"] = {key: value for key, value in item["resource"].items() if key in fields}
    return projected


def create_mcp_server(
    backend: HistoryBackend,
    *,
    resource_server_url: str,
    policy_versions: Mapping[str, str] | None = None,
    historical_scopes_by_purpose: Mapping[str, Collection[str]] | None = None,
    projections: Mapping[str, Collection[str]] | None = None,
    server_name: str = "clinical-state-protocol",
) -> Server:
    """Build a read-only MCP Server exposing one as-of clinical state tool."""
    policy = dict(policy_versions or _DEFAULT_POLICY)
    tool = types.Tool(
        name=TOOL_NAME,
        description=(
            "Resolve an authorized point-in-time FHIR R5 clinical Snapshot and Receipt "
            "as of a decision cutoff."
        ),
        input_schema=deepcopy(REQUEST_SCHEMA),
        annotations=types.ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        ),
    )

    async def handle_list_tools(
        _ctx: ServerRequestContext[Any],
        _params: types.PaginatedRequestParams | None,
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[tool])

    async def handle_call_tool(
        _ctx: ServerRequestContext[Any],
        params: types.CallToolRequestParams,
    ) -> types.CallToolResult:
        if params.name != TOOL_NAME:
            return _json_result({"code": "unknownTool"}, is_error=True)

        token = validate_access_token(
            get_access_token(),
            resource_server_url=resource_server_url,
        )
        if token is None:
            return _json_result(
                {"code": "unauthorized", "message": "Invalid or missing bearer token"},
                is_error=True,
            )

        request = params.arguments
        if not isinstance(request, dict):
            return _json_result(
                {"code": "invalidRequest", "message": "Expected a Request object"},
                is_error=True,
            )

        error = next(_REQUEST_VALIDATOR.iter_errors(request), None)
        if error is not None:
            return _json_result(
                {"code": "invalidRequest", "message": error.message},
                is_error=True,
            )

        projection_id = request["projection"]["id"]
        if projections is not None and projection_id not in projections:
            return _json_result(
                {"code": "invalidRequest", "message": "Unknown projection"},
                is_error=True,
            )

        filter_types = request.get("filters", {}).get("resourceTypes")
        requested_types = set(filter_types) if filter_types is not None else None
        # Backend uses its own credentials; the client MCP token is never forwarded.
        resources, coverage = backend.load_history(
            request["patient"],
            resource_types=requested_types,
        )
        authorized_resources = authorize_resources(
            resources,
            request=request,
            token=token,
            historical_scopes_by_purpose=historical_scopes_by_purpose,
        )

        try:
            snapshot = query(request, authorized_resources, coverage=coverage)
        except HistoryUnavailable:
            return _json_result({"code": "historyUnavailable"}, is_error=True)
        except ValueError as exc:
            return _json_result({"code": "invalidRequest", "message": str(exc)}, is_error=True)

        if projections is not None:
            snapshot = _project_snapshot(snapshot, projections[projection_id])

        snapshot_bytes = json.dumps(snapshot, separators=(",", ":")).encode("utf-8")
        receipt_coverage = {
            key: coverage[key]
            for key in _RECEIPT_COVERAGE_FIELDS
            if coverage is not None and key in coverage
        }
        receipt = build_receipt(
            snapshot_bytes,
            snapshot_bytes,
            policy=policy,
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
        return _json_result({"snapshot": snapshot, "receipt": receipt})

    return Server(
        server_name,
        version="0.1.0",
        on_list_tools=handle_list_tools,
        on_call_tool=handle_call_tool,
    )


def create_http_app(
    backend: HistoryBackend,
    *,
    token_verifier: TokenVerifier,
    issuer_url: str,
    resource_server_url: str,
    policy_versions: Mapping[str, str] | None = None,
    historical_scopes_by_purpose: Mapping[str, Collection[str]] | None = None,
    projections: Mapping[str, Collection[str]] | None = None,
    streamable_http_path: str = "/mcp",
    stateless_http: bool = True,
    json_response: bool = True,
) -> Starlette:
    """Build a Streamable HTTP ASGI app protected by OAuth 2.1 bearer auth (RFC 8707)."""
    server = create_mcp_server(
        backend,
        resource_server_url=resource_server_url,
        policy_versions=policy_versions,
        historical_scopes_by_purpose=historical_scopes_by_purpose,
        projections=projections,
    )
    resource_url = AnyHttpUrl(resource_server_url)
    auth = AuthSettings(
        issuer_url=AnyHttpUrl(issuer_url),
        resource_server_url=resource_url,
        validate_token_resource=True,
    )
    allowed_host = urlparse(str(resource_url)).netloc
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[allowed_host] if allowed_host else [],
    )
    return server.streamable_http_app(
        streamable_http_path=streamable_http_path,
        stateless_http=stateless_http,
        json_response=json_response,
        auth=auth,
        token_verifier=token_verifier,
        transport_security=transport_security,
    )
