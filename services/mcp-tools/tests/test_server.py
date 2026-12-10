"""
The tools over the real MCP protocol, with the client connected in-process.

What a client sees (names, descriptions, labels) and what the server enforces
(confirmation tokens, unknown arguments) — the parts a refactor could quietly
break without any handler test noticing.
"""

from __future__ import annotations

import pytest
from app.catalog import CATALOG
from app.confirmation import mint
from app.server import CONFIRMATION_META_KEY, CUSTOMER_META_KEY, mcp
from mcp import Client
from mcp.shared.exceptions import MCPError
from voiceops_telemetry import metrics

from tests.conftest import SECRET

MUTATING = {"cancel_booking", "reschedule_booking"}
_CANCEL_OK = (200, {"pnr": "K4TQ2B", "status": "CANCELLED"})


async def _tools():
    async with Client(mcp) as client:
        return {t.name: t for t in (await client.list_tools()).tools}


async def test_all_nine_tools_are_served_with_their_exact_descriptions() -> None:
    tools = await _tools()

    assert set(tools) == set(CATALOG)
    for name, tool in tools.items():
        assert tool.description == CATALOG[name]["description"]
        properties = tool.input_schema["properties"]
        assert set(properties) == set(CATALOG[name]["arguments"])
        for arg, text in CATALOG[name]["arguments"].items():
            assert properties[arg]["description"] == text
        # The handler's MCP context is plumbing, never an argument the model sees.
        assert "ctx" not in properties


async def test_mutating_tools_are_labelled_destructive_and_the_rest_read_only() -> None:
    tools = await _tools()

    for name, tool in tools.items():
        if name in MUTATING:
            assert tool.annotations.destructive_hint is True
            assert tool.annotations.read_only_hint is False
        else:
            assert tool.annotations.read_only_hint is True


async def test_a_read_only_tool_answers_with_structured_content(flight_service) -> None:
    flight_service({("GET", "/v1/bookings/K4TQ2B"): (200, {"pnr": "K4TQ2B", "status": "CONFIRMED"})})

    async with Client(mcp) as client:
        result = await client.call_tool("get_booking", {"pnr": "K4TQ2B"})

    assert result.is_error is False
    assert result.structured_content["ok"] is True
    assert result.structured_content["data"]["status"] == "CONFIRMED"


async def test_a_failure_carries_its_code_and_retryable_flag(flight_service) -> None:
    flight_service({("POST", "/v1/bookings/K4TQ2B/cancel"): (
        503, {"error": {"code": "SERVICE_UNAVAILABLE", "message": "down", "retryable": True}})})
    token = mint(SECRET, "cancel_booking", "K4TQ2B")

    async with Client(mcp) as client:
        result = await client.call_tool("cancel_booking", {"pnr": "K4TQ2B"},
                                        meta={CONFIRMATION_META_KEY: token})

    assert result.is_error is True
    # The AI service queues a retry on exactly this flag.
    assert result.structured_content["error_code"] == "SERVICE_UNAVAILABLE"
    assert result.structured_content["retryable"] is True


async def test_cancel_without_a_confirmation_token_never_reaches_the_flight_service(
    flight_service,
) -> None:
    calls = flight_service({("POST", "/v1/bookings/K4TQ2B/cancel"): _CANCEL_OK})
    refused = metrics.mcp_refused_total.labels("confirmation_required")
    before = refused._value.get()

    async with Client(mcp) as client:
        result = await client.call_tool("cancel_booking", {"pnr": "K4TQ2B"})

    assert result.structured_content["error_code"] == "CONFIRMATION_REQUIRED"
    assert calls == []
    # Counted: a refusal here should never happen in normal operation.
    assert refused._value.get() == before + 1


async def test_cancel_with_the_gates_token_runs(flight_service) -> None:
    calls = flight_service({("POST", "/v1/bookings/K4TQ2B/cancel"): _CANCEL_OK})
    token = mint(SECRET, "cancel_booking", "K4TQ2B")

    async with Client(mcp) as client:
        result = await client.call_tool("cancel_booking", {"pnr": "K4TQ2B"},
                                        meta={CONFIRMATION_META_KEY: token})

    assert result.structured_content["ok"] is True
    assert calls == [("POST", "/v1/bookings/K4TQ2B/cancel")]


@pytest.mark.parametrize(
    ("tool", "pnr", "why"),
    [
        ("cancel_booking", "X1Y5M7", "another booking"),
        ("reschedule_booking", "K4TQ2B", "another tool"),
    ],
)
async def test_a_token_for_something_else_is_refused(flight_service, tool, pnr, why) -> None:
    calls = flight_service({})
    token = mint(SECRET, "cancel_booking", "K4TQ2B")   # approves cancelling K4TQ2B only
    arguments = {"pnr": pnr} | ({"flight_number": "6E2134"} if tool == "reschedule_booking" else {})

    async with Client(mcp) as client:
        result = await client.call_tool(tool, arguments, meta={CONFIRMATION_META_KEY: token})

    assert result.structured_content["error_code"] == "CONFIRMATION_REQUIRED", why
    assert calls == []


ME = "6f1c2d3e-0000-4000-8000-00000000abcd"
SOMEONE = "11111111-2222-4333-8444-555555555555"


async def test_a_customers_lookup_is_scoped_to_them(flight_service) -> None:
    calls = flight_service({("GET", "/v1/bookings/K4TQ2B"): (200, {"pnr": "K4TQ2B",
                                                                   "status": "CONFIRMED"})})
    async with Client(mcp) as client:
        await client.call_tool("get_booking", {"pnr": "K4TQ2B"}, meta={CUSTOMER_META_KEY: ME})
        await client.call_tool("check_refund_status", {"pnr": "K4TQ2B"},
                               meta={CUSTOMER_META_KEY: ME})
        await client.call_tool("get_booking", {"pnr": "K4TQ2B"})  # staff: no scope

    assert calls.customers == [ME, ME, None]


async def test_a_customers_cancel_runs_only_with_a_token_minted_for_them(flight_service) -> None:
    calls = flight_service({("POST", "/v1/bookings/K4TQ2B/cancel"): _CANCEL_OK})
    theirs = mint(SECRET, "cancel_booking", "K4TQ2B", customer=ME)
    staff = mint(SECRET, "cancel_booking", "K4TQ2B")

    async with Client(mcp) as client:
        # A token for this customer, replayed for another, or with the scope
        # dropped, or a staff token used inside a customer's conversation.
        for token, scope in ((theirs, SOMEONE), (theirs, None), (staff, ME)):
            meta = {CONFIRMATION_META_KEY: token} | ({CUSTOMER_META_KEY: scope} if scope else {})
            result = await client.call_tool("cancel_booking", {"pnr": "K4TQ2B"}, meta=meta)
            assert result.structured_content["error_code"] == "CONFIRMATION_REQUIRED"
        assert calls == []

        result = await client.call_tool("cancel_booking", {"pnr": "K4TQ2B"},
                                        meta={CONFIRMATION_META_KEY: theirs,
                                              CUSTOMER_META_KEY: ME})
    assert result.structured_content["ok"] is True
    assert calls.customers == [ME]


async def test_unknown_arguments_are_refused_before_any_handler_runs(flight_service) -> None:
    calls = flight_service({})

    async with Client(mcp) as client:
        with pytest.raises(MCPError, match="does not accept: evil"):
            await client.call_tool("get_booking", {"pnr": "K4TQ2B", "evil": "1"})

    assert calls == []
