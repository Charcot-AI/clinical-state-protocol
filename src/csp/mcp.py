"""MCP binding: one read-only tool that answers a Request with a Snapshot and a Receipt."""

import json
import time
from pathlib import Path
from urllib.parse import urlparse

from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl, ValidationError

from csp import HistoryUnavailable, query
from csp.core import VERSION

TOOL_NAME = "query_state"
REQUEST_SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas" / "request.schema.json").read_text("utf-8")
)
_VALIDATOR = Draft202012Validator(
    REQUEST_SCHEMA, format_checker=Draft202012Validator.FORMAT_CHECKER
)
_DELIVERY = {"mediaType": "application/json", "stage": "mcp-tool-result", "truncated": False}


def audience_matches(token_resource, expected_resource):
    """Compare RFC 8707 resource indicators as normalized HTTP(S) URLs."""
    try:
        actual, expected = AnyHttpUrl(token_resource or ""), AnyHttpUrl(expected_resource)
    except ValidationError:
        return False
    return str(actual).removesuffix("/") == str(expected).removesuffix("/")


def _valid_token(resource_server_url):
    token = get_access_token()
    if token is None or (token.expires_at is not None and token.expires_at < int(time.time())):
        return None
    # A token issued for another server must not be replayed here.
    return token if audience_matches(token.resource, resource_server_url) else None


def _result(payload, *, is_error=False):
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, separators=(",", ":")))],
        structured_content=payload,
        is_error=is_error,
    )


def create_mcp_server(open_source, *, resource_server_url, now=None, server_name="csp"):
    """Build a read-only MCP server whose single tool queries the state at a cutoff.

    `open_source(token)` returns the source for one caller. The source reads with
    its own credentials, so the caller's bearer token never reaches the backend.
    """
    tool = types.Tool(
        name=TOOL_NAME,
        description="Return the items a caller could read at a cutoff, with a receipt.",
        input_schema=REQUEST_SCHEMA,
        annotations=types.ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
        ),
    )

    async def list_tools(_ctx, _params):
        return types.ListToolsResult(tools=[tool])

    async def call_tool(_ctx, params):
        if params.name != TOOL_NAME:
            return _result({"code": "unknownTool"}, is_error=True)
        token = _valid_token(resource_server_url)
        if token is None:
            return _result(
                {"code": "unauthorized", "message": "Invalid or missing bearer token"},
                is_error=True,
            )
        request = params.arguments or {}
        error = next(_VALIDATOR.iter_errors(request), None)
        try:
            if error is not None:
                raise ValueError(error.message)
            snapshot, receipt = query(request, open_source(token), now=now, delivery=_DELIVERY)
        # The refusal carries no detail, so it cannot reveal what the caller may not read.
        except HistoryUnavailable:
            return _result({"code": HistoryUnavailable.code}, is_error=True)
        except ValueError as exc:
            return _result({"code": "invalidRequest", "message": str(exc)}, is_error=True)
        return _result({"snapshot": snapshot, "receipt": receipt})

    return Server(server_name, version=VERSION, on_list_tools=list_tools, on_call_tool=call_tool)


def create_http_app(
    open_source,
    *,
    token_verifier,
    issuer_url,
    resource_server_url,
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
):
    """Build a Streamable HTTP app protected by OAuth 2.1 bearer tokens (RFC 8707)."""
    server = create_mcp_server(open_source, resource_server_url=resource_server_url)
    resource_url = AnyHttpUrl(resource_server_url)
    allowed_host = urlparse(str(resource_url)).netloc
    return server.streamable_http_app(
        streamable_http_path=streamable_http_path,
        stateless_http=stateless_http,
        json_response=json_response,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(issuer_url),
            resource_server_url=resource_url,
            validate_token_resource=True,
        ),
        token_verifier=token_verifier,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[allowed_host] if allowed_host else [],
        ),
    )
