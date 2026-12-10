"""
The MCP client adapter (`app/tools/mcp.py`), against a real MCP server.

The server is built here, in-process: the real protocol with no network, and no
dependency on the mcp-tools service's code. It mimics that service's contract —
structured `{"ok": ...}` results, annotations, the confirmation token in `_meta`
— and adds the cases a well-behaved server never produces.
"""

from __future__ import annotations

from typing import Any

import httpx2
import pytest
from app.config import settings
from app.core import caller as callers
from app.tools import mcp as adapter
from app.tools.base import ToolRegistry
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import Context, MCPServer
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS, CallToolResult, TextContent, ToolAnnotations

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True)


def _ok(data: dict[str, Any]) -> CallToolResult:
    structured = {"ok": True, "data": data, "duration_ms": 1}
    return CallToolResult(content=[TextContent(type="text", text="ok")],
                          structured_content=structured)


def _fail(code: str, message: str, retryable: bool) -> CallToolResult:
    structured = {"ok": False, "error_code": code, "message": message,
                  "retryable": retryable, "duration_ms": 1}
    return CallToolResult(content=[TextContent(type="text", text=message)],
                          structured_content=structured, is_error=True)


class RejectExtraArguments:
    """Like the real server's ArgumentGuard: a protocol error, not a tool result."""

    async def __call__(self, ctx, call_next):
        if ctx.method == "tools/call" and "unexpected" in (ctx.params.get("arguments") or {}):
            raise MCPError(INVALID_PARAMS, "get_booking does not accept: unexpected")
        return await call_next(ctx)


def build_server() -> MCPServer:
    server = MCPServer("test-tools", middleware=[RejectExtraArguments()])

    async def get_booking(pnr: str) -> CallToolResult:
        if pnr == "MISSING":
            return _fail("NOT_FOUND", "no such booking", retryable=False)
        if pnr == "FLAKY":
            return _fail("UPSTREAM_TIMEOUT", "flight service slow", retryable=True)
        return _ok({"pnr": pnr, "status": "CONFIRMED"})

    async def cancel_booking(pnr: str, ctx: Context) -> CallToolResult:
        meta = ctx.request_context.meta
        return _ok({"pnr": pnr,
                    "token": meta.get(adapter.CONFIRMATION_META_KEY) if meta else None,
                    "customer": meta.get(adapter.CUSTOMER_META_KEY) if meta else None})

    async def check_flight_status(flight_number: str) -> CallToolResult:
        return _ok({"flight_number": flight_number})

    async def plain_text(value: str) -> str:
        return value

    server.add_tool(get_booking, name="get_booking", description="Look up a booking.",
                    annotations=READ)
    server.add_tool(cancel_booking, name="cancel_booking", description="Cancel it.",
                    annotations=WRITE)
    # Named as read-only on our list, but the server does not say so: gated.
    server.add_tool(check_flight_status, name="check_flight_status",
                    description="Flight status.")
    # Unknown to us, and claims to be read-only: gated anyway.
    server.add_tool(plain_text, name="brand_new_tool", description="Something new.",
                    annotations=READ)
    return server


@pytest.fixture
def server(monkeypatch) -> MCPServer:
    instance = build_server()
    monkeypatch.setattr(adapter, "_connect", lambda: instance)
    return instance


@pytest.fixture
async def tools(server) -> ToolRegistry:
    registry = ToolRegistry()
    await adapter.load_tools(registry)
    return registry


# ---------- Loading ----------


async def test_the_registry_holds_exactly_the_servers_tools(tools) -> None:
    assert sorted(tools.tools) == [
        "brand_new_tool", "cancel_booking", "check_flight_status", "get_booking",
    ]
    assert tools.get("get_booking").description == "Look up a booking."


async def test_schemas_arrive_without_pydantic_titles(tools) -> None:
    schema = tools.get("get_booking").parameters
    assert schema["properties"] == {"pnr": {"type": "string"}}
    assert schema["required"] == ["pnr"]
    assert "title" not in schema


def test_a_property_called_title_survives() -> None:
    schema = {"title": "X", "properties": {"title": {"title": "Title", "type": "string"}}}
    assert adapter._strip_titles(schema) == {"properties": {"title": {"type": "string"}}}


async def test_mutating_is_decided_here_and_fails_closed(tools) -> None:
    """Read-only only when on our list AND marked so by the server."""
    assert tools.get("get_booking").mutating is False
    assert tools.get("cancel_booking").mutating is True
    # On our list, but the server did not mark it read-only.
    assert tools.get("check_flight_status").mutating is True
    # The server says read-only, but we have never heard of it.
    assert tools.get("brand_new_tool").mutating is True


async def test_loading_again_replaces_rather_than_duplicates(tools) -> None:
    await adapter.load_tools(tools)
    assert len(tools.tools) == 4


async def test_startup_gives_up_with_a_clear_error(monkeypatch) -> None:
    monkeypatch.setattr(settings, "mcp_tools_url", "http://127.0.0.1:9/mcp")
    monkeypatch.setattr(settings, "mcp_startup_attempts", 2)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(adapter.asyncio, "sleep", no_sleep)

    with pytest.raises(RuntimeError, match="could not load tools"):
        await adapter.load_tools_at_startup(ToolRegistry())


# ---------- Calling ----------


async def test_success_maps_to_the_tools_data(tools) -> None:
    result = await tools.run("get_booking", {"pnr": "K4TQ2B"})
    assert result.ok
    assert result.data == {"pnr": "K4TQ2B", "status": "CONFIRMED"}


async def test_failure_keeps_its_code_and_retryable_flag(tools) -> None:
    """`retryable` decides whether the queue retries a confirmed change. It must survive."""
    missing = await tools.run("get_booking", {"pnr": "MISSING"})
    flaky = await tools.run("get_booking", {"pnr": "FLAKY"})

    assert (missing.ok, missing.error_code, missing.retryable) == (False, "NOT_FOUND", False)
    assert (flaky.ok, flaky.error_code, flaky.retryable) == (False, "UPSTREAM_TIMEOUT", True)


async def test_the_confirmation_token_travels_in_meta(tools) -> None:
    result = await tools.run("cancel_booking", {"pnr": "K4TQ2B"}, confirmation="v1.1.abc")
    assert result.data["token"] == "v1.1.abc"


async def test_no_token_means_no_meta(tools) -> None:
    result = await tools.run("cancel_booking", {"pnr": "K4TQ2B"})
    assert result.data["token"] is None


async def test_a_customers_conversation_carries_their_scope(tools) -> None:
    callers.use(callers.Caller(user="u", role="USER", customer="c-1"))
    result = await tools.run("cancel_booking", {"pnr": "K4TQ2B"}, confirmation="t")
    assert result.data["customer"] == "c-1"


async def test_a_staff_conversation_carries_no_scope(tools) -> None:
    callers.use(callers.Caller(user="u", role="ADMIN"))
    result = await tools.run("cancel_booking", {"pnr": "K4TQ2B"})
    assert result.data["customer"] is None


async def test_a_result_in_another_shape_is_not_mistaken_for_success(server) -> None:
    result = await adapter.call_tool("brand_new_tool", {"value": "hello"})
    assert not result.ok
    assert result.error_code == "MALFORMED_RESPONSE"


async def test_a_protocol_level_rejection_becomes_invalid_arguments(server) -> None:
    result = await adapter.call_tool("get_booking", {"pnr": "K4TQ2B", "unexpected": "1"})
    assert (result.ok, result.error_code, result.retryable) == (False, "INVALID_ARGUMENTS", False)


# ---------- Transport failures ----------


async def test_an_unreachable_tool_server_is_retryable(monkeypatch) -> None:
    """Retryable, so a confirmed change is queued rather than lost."""
    monkeypatch.setattr(settings, "mcp_tools_url", "http://127.0.0.1:9/mcp")

    result = await adapter.call_tool("cancel_booking", {"pnr": "K4TQ2B"}, "token")

    assert (result.ok, result.error_code, result.retryable) == (False, "TOOLS_UNAVAILABLE", True)


async def test_a_refused_bearer_token_is_not_retryable(monkeypatch) -> None:
    """A misconfigured secret will not fix itself; retrying would only repeat it."""

    def refuse(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, json={"error": {"code": "UNAUTHORIZED"}})

    def connect():
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(refuse))
        return streamable_http_client("http://tools.test/mcp", http_client=client)

    monkeypatch.setattr(adapter, "_connect", connect)

    result = await adapter.call_tool("get_booking", {"pnr": "K4TQ2B"})

    assert (result.ok, result.error_code, result.retryable) == (False, "TOOLS_ERROR", False)
