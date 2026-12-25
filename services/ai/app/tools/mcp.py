"""
The agent's tools, fetched from the mcp-tools service over MCP.

At startup the tool list is read from the server and registered, so the model
sees exactly the names, descriptions and schemas the server publishes. Each call
then goes over MCP's streamable HTTP transport with the bearer secret, and a
mutating call carries the confirmation gate's signed token in the request's
`_meta`.

Three decisions worth knowing about:

**Which tools are mutating is decided here, not by the server.** The server
annotates its tools (`readOnlyHint` / `destructiveHint`), but the gate is this
service's safety property and cannot rest on another service's say-so. A tool
counts as read-only only if it is in READ_ONLY below *and* the server marks it
read-only; anything else — including a tool this file has never heard of — is
treated as mutating and goes through the gate. Fail closed.

**A fresh MCP client per call.** Measured: 5.5ms per call against 0.8ms for a
reused session. But a reused client dies for good when the tool server restarts
("Connection closed", and a CancelledError leaks into the caller), so one long-lived
session would turn a routine redeploy of mcp-tools into an outage of every tool
until this service was restarted too. 5ms against a 1-3s turn is the cheaper side.

**Failures stay values.** Every outcome comes back as a ToolResult, as before
MCP: an unreachable tool server is a retryable TOOLS_UNAVAILABLE that the model
can explain and the retry queue can pick up, not an exception that fails the turn.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS, REQUEST_TIMEOUT, CallToolResult, TextContent

from app.config import settings
from app.core import caller
from app.tools.base import Tool, ToolRegistry, ToolResult, registry

log = logging.getLogger(__name__)

# Where a mutating call carries the gate's approval. Must match mcp-tools.
CONFIRMATION_META_KEY = "voiceops/confirmation"
CUSTOMER_META_KEY = "voiceops/customer"

# The only tools allowed to skip the confirmation gate.
READ_ONLY = frozenset({
    "check_aircraft_position",
    "check_airport_weather",
    "check_flight_status",
    "check_refund_status",
    "escalate_to_human",
    "get_booking",
    "get_reschedule_options",
    "search_policy",
})
# Listed for the tests and the reader; any tool not in READ_ONLY is gated anyway.
MUTATING = frozenset({"cancel_booking", "reschedule_booking"})


def _connect() -> Any:
    """What `Client` connects to. Tests replace this with an in-process server."""
    http = create_mcp_http_client(
        headers={"Authorization": f"Bearer {settings.mcp_auth_token}"},
        timeout=httpx2.Timeout(settings.mcp_call_timeout_sec),
    )
    return streamable_http_client(settings.mcp_tools_url, http_client=http)


def _client() -> Client:
    return Client(_connect(), read_timeout_seconds=settings.mcp_call_timeout_sec)


# ---------- Loading ----------


def _strip_titles(schema: Any) -> Any:
    """
    Drop the "title" keys Pydantic adds to every schema ("Pnr", "Flight Number").

    The model was evaluated against schemas without them; they are tokens on
    every request that say nothing the property name does not. Only the keyword
    is dropped — a *property* called "title" would survive.
    """
    if isinstance(schema, list):
        return [_strip_titles(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "title" and isinstance(value, str):
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = {name: _strip_titles(sub) for name, sub in value.items()}
        else:
            out[key] = _strip_titles(value)
    return out


def _is_read_only(name: str, annotations: Any) -> bool:
    return name in READ_ONLY and bool(annotations and annotations.read_only_hint)


def _handler(name: str):
    async def handle(arguments: dict[str, Any], confirmation: str | None) -> ToolResult:
        return await call_tool(name, arguments, confirmation)
    return handle


async def load_tools(target: ToolRegistry = registry) -> list[str]:
    """Replace the registry's contents with the server's tools. Raises if unreachable."""
    tools = []
    async with _client() as client:
        cursor = None
        while True:
            page = await client.list_tools(cursor=cursor)
            tools.extend(page.tools)
            cursor = page.next_cursor
            if not cursor:
                break

    target.clear()
    for tool in tools:
        read_only = _is_read_only(tool.name, tool.annotations)
        if not read_only and tool.name not in MUTATING:
            log.warning("tool %s is not known to be read-only; gating it as mutating",
                        tool.name)
        target.register(Tool(
            name=tool.name,
            description=tool.description or "",
            parameters=_strip_titles(tool.input_schema),
            handler=_handler(tool.name),
            mutating=not read_only,
        ))
    return sorted(target.tools)


async def load_tools_at_startup(target: ToolRegistry = registry) -> list[str]:
    """
    `load_tools`, retried while the tool server boots.

    Startup fails if it never answers: a voice agent with no tools would greet
    callers and then be unable to do anything for them, which is worse than not
    starting.
    """
    attempts = max(1, settings.mcp_startup_attempts)
    for attempt in range(1, attempts + 1):
        try:
            return await load_tools(target)
        except Exception as exc:
            if attempt == attempts:
                raise RuntimeError(
                    f"could not load tools from {settings.mcp_tools_url} after "
                    f"{attempts} attempts: {_describe(exc)}"
                ) from exc
            log.warning("tool server not ready (%s), retrying", _describe(exc))
            await asyncio.sleep(min(2.0, 0.25 * 2 ** (attempt - 1)))
    raise AssertionError("unreachable")


# ---------- Calling ----------


async def call_tool(
    name: str, arguments: dict[str, Any], confirmation: str | None = None
) -> ToolResult:
    started = time.perf_counter()

    def elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    meta: dict[str, str] = {}
    if confirmation:
        meta[CONFIRMATION_META_KEY] = confirmation
    if customer := caller.current().customer:
        # The tool server and flight service only find this customer's bookings.
        meta[CUSTOMER_META_KEY] = customer
    try:
        async with _client() as client:
            result = await client.call_tool(name, arguments, meta=meta or None)
    except Exception as exc:  # never BaseException: cancellation must propagate
        return _failure_from(exc, elapsed())

    return _result_from(result, elapsed())


def _result_from(result: CallToolResult, duration_ms: int) -> ToolResult:
    structured = result.structured_content
    if isinstance(structured, dict) and "ok" in structured:
        if structured["ok"]:
            return ToolResult.success(structured.get("data") or {}, duration_ms=duration_ms)
        return ToolResult.failure(
            structured.get("error_code") or "TOOL_FAILED",
            structured.get("message") or "the tool failed",
            retryable=bool(structured.get("retryable")),
            duration_ms=duration_ms,
        )

    # Not our result shape: an error raised inside the server's own machinery
    # (argument validation, say) comes back as text with isError set.
    text = " ".join(block.text for block in result.content if isinstance(block, TextContent))
    return ToolResult.failure(
        "TOOLS_ERROR" if result.is_error else "MALFORMED_RESPONSE",
        text[:300] or "the tool server returned an unexpected result",
        duration_ms=duration_ms,
    )


def _leaves(exc: BaseException) -> list[BaseException]:
    """The real errors inside the task-group ExceptionGroups the SDK raises."""
    if isinstance(exc, BaseExceptionGroup):
        return [leaf for inner in exc.exceptions for leaf in _leaves(inner)]
    return [exc]


def _describe(exc: BaseException) -> str:
    return "; ".join(f"{type(leaf).__name__}: {leaf}" for leaf in _leaves(exc))[:300]


def _failure_from(exc: Exception, duration_ms: int) -> ToolResult:
    leaves = _leaves(exc)
    timed_out = any(
        isinstance(leaf, httpx2.TimeoutException | TimeoutError)
        or (isinstance(leaf, MCPError) and leaf.code == REQUEST_TIMEOUT)
        for leaf in leaves
    )
    if timed_out:
        return ToolResult.failure(
            "TOOLS_TIMEOUT",
            f"The tool service did not answer within {settings.mcp_call_timeout_sec}s",
            retryable=True, duration_ms=duration_ms,
        )
    if any(isinstance(leaf, httpx2.TransportError) for leaf in leaves):
        return ToolResult.failure(
            "TOOLS_UNAVAILABLE", f"Could not reach the tool service: {_describe(exc)}",
            retryable=True, duration_ms=duration_ms,
        )
    rejected = next((leaf for leaf in leaves if isinstance(leaf, MCPError)), None)
    if rejected is not None and rejected.code == INVALID_PARAMS:
        return ToolResult.failure("INVALID_ARGUMENTS", rejected.message,
                                  duration_ms=duration_ms)

    # A refused bearer token lands here, as does anything unexpected. Not
    # retryable: repeating a misconfigured call cannot fix it, and for a mutating
    # tool it is unknown whether the change happened.
    log.error("tool call failed: %s", _describe(exc))
    return ToolResult.failure(
        "TOOLS_ERROR", f"The tool service refused the call: {_describe(exc)}",
        duration_ms=duration_ms,
    )
