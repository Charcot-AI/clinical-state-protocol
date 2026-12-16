"""Helpers that call the MCP tool the way a client would, with a synthetic token."""

import time
from contextlib import asynccontextmanager

import anyio
from mcp.client.session import ClientSession
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.shared.memory import create_client_server_memory_streams

from csp.mcp import TOOL_NAME, create_mcp_server

RESOURCE_SERVER_URL = "https://csp.example.test/mcp"


def token(name="valid-token", *, expires_in=3600, resource=RESOURCE_SERVER_URL, **claims):
    """Build a synthetic access token."""
    return AccessToken(
        token=name,
        client_id="agent-client",
        scopes=["patient/ServiceRequest.rs", "patient/Observation.rs"],
        expires_at=int(time.time()) + expires_in,
        resource=resource,
        claims=claims,
    )


@asynccontextmanager
async def _session(server):
    async with (
        create_client_server_memory_streams() as (client_streams, server_streams),
        anyio.create_task_group() as tasks,
    ):
        tasks.start_soon(
            server.run, server_streams[0], server_streams[1], server.create_initialization_options()
        )
        async with ClientSession(client_streams[0], client_streams[1]) as session:
            await session.initialize()
            yield session
        tasks.cancel_scope.cancel()


def list_tools(server):
    """List the tools a client sees."""

    async def run():
        async with _session(server) as session:
            return (await session.list_tools()).tools

    return anyio.run(run)


def call_tool(open_source, request, *, access_token=None, now=None, name=TOOL_NAME):
    """Call the tool in memory as the bearer of a token and return its result."""
    server = create_mcp_server(open_source, resource_server_url=RESOURCE_SERVER_URL, now=now)

    async def run():
        async with _session(server) as session:
            marker = auth_context_var.set(AuthenticatedUser(access_token or token()))
            try:
                return await session.call_tool(name, request)
            finally:
                auth_context_var.reset(marker)

    return anyio.run(run)
