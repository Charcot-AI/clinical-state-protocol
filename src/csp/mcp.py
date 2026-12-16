"""MCP binding: read-only tools that answer a Request with a Snapshot or one of its files."""

import json
import time
from base64 import b64encode
from pathlib import Path
from urllib.parse import urlparse

from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl, ValidationError

from csp import HistoryUnavailable, NotFound, query
from csp.core import VERSION, attachment

TOOL_NAME = "query_state"
READ_TOOL_NAME = "read_attachment"
# A wheel carries the schemas inside the package; a checkout keeps them at the repository root.
_SCHEMAS = Path(__file__).resolve().parent / "schemas"
if not _SCHEMAS.is_dir():
    _SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
REQUEST_SCHEMA = json.loads((_SCHEMAS / "request.schema.json").read_text("utf-8"))
_VALIDATOR = Draft202012Validator(
    REQUEST_SCHEMA, format_checker=Draft202012Validator.FORMAT_CHECKER
)
# Reading a file takes the request that listed it and the digest that names it.
READ_SCHEMA = {
    "type": "object",
    "required": ["request", "digest"],
    "additionalProperties": False,
    "properties": {
        "request": REQUEST_SCHEMA,
        "digest": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
    },
}
_READ_VALIDATOR = Draft202012Validator(
    READ_SCHEMA, format_checker=Draft202012Validator.FORMAT_CHECKER
)
_READ_ONLY = types.ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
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


def _file(descriptor, data):
    # An embedded resource carries the media type, so a client can hand over audio or a PDF.
    resource = types.BlobResourceContents(
        uri=f"urn:sha256:{descriptor['digest']}",
        mime_type=descriptor["mediaType"],
        blob=b64encode(data).decode("ascii"),
    )
    return types.CallToolResult(
        content=[types.EmbeddedResource(type="resource", resource=resource)], is_error=False
    )


def create_mcp_server(open_source, *, resource_server_url, now=None, server_name="csp"):
    """Build a read-only MCP server that queries the state at a cutoff and reads its files.

    `open_source(token)` returns the source for one caller. The source reads with
    its own credentials, so the caller's bearer token never reaches the backend.
    """
    tools = [
        types.Tool(
            name=TOOL_NAME,
            description="Return the items a caller could read at a cutoff, with a receipt.",
            input_schema=REQUEST_SCHEMA,
            annotations=_READ_ONLY,
        ),
        types.Tool(
            name=READ_TOOL_NAME,
            description="Return a file listed in the snapshot that answers the request.",
            input_schema=READ_SCHEMA,
            annotations=_READ_ONLY,
        ),
    ]

    async def list_tools(_ctx, _params):
        return types.ListToolsResult(tools=tools)

    async def call_tool(_ctx, params):
        if params.name not in (TOOL_NAME, READ_TOOL_NAME):
            return _result({"code": "unknownTool"}, is_error=True)
        token = _valid_token(resource_server_url)
        if token is None:
            return _result(
                {"code": "unauthorized", "message": "Invalid or missing bearer token"},
                is_error=True,
            )
        arguments = params.arguments or {}
        reading = params.name == READ_TOOL_NAME
        error = next((_READ_VALIDATOR if reading else _VALIDATOR).iter_errors(arguments), None)
        try:
            if error is not None:
                raise ValueError(error.message)
            source = open_source(token)
            if reading:
                snapshot, _ = query(arguments["request"], source, now=now)
                return _file(*attachment(snapshot, source, arguments["digest"]))
            snapshot, receipt = query(arguments, source, now=now, delivery=_DELIVERY)
        # A refusal carries no detail, so it cannot reveal what the caller may not read.
        except (HistoryUnavailable, NotFound) as refusal:
            return _result({"code": refusal.code}, is_error=True)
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
