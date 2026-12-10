"""
The AI service against the real mcp-tools service (`make up` first).

Unit tests stub the tools; these check the real wiring — the shared secrets in
.env, the tool list the model will be offered, and that the tool server refuses
a change the gate did not sign. Every booking reference here is one that does
not exist, so nothing can be changed even if a refusal were to fail.
"""

from __future__ import annotations

import pytest
from app.config import settings
from app.tools import confirmation
from app.tools import mcp as adapter
from app.tools.base import ToolRegistry

pytestmark = pytest.mark.integration

NO_SUCH_BOOKING = "ZZ0000"


@pytest.fixture
async def live() -> ToolRegistry:
    if not settings.mcp_auth_token:
        pytest.skip("MCP_AUTH_TOKEN is not set")
    registry = ToolRegistry()
    await adapter.load_tools(registry)
    return registry


async def test_the_live_tool_list_is_the_one_the_gate_expects(live) -> None:
    assert set(live.tools) == adapter.READ_ONLY | adapter.MUTATING
    assert {n for n, t in live.tools.items() if t.mutating} == adapter.MUTATING


async def test_a_lookup_reaches_the_flight_service(live) -> None:
    result = await live.run("get_booking", {"pnr": NO_SUCH_BOOKING})
    # NOT_FOUND comes from the flight service, so the whole chain answered.
    assert (result.ok, result.error_code) == (False, "BOOKING_NOT_FOUND")


async def test_a_change_without_the_gates_token_is_refused(live) -> None:
    result = await live.run("cancel_booking", {"pnr": NO_SUCH_BOOKING})
    assert result.error_code == "CONFIRMATION_REQUIRED"


async def test_a_change_with_the_gates_token_gets_through(live) -> None:
    token = confirmation.mint(settings.tools_confirmation_secret, "cancel_booking",
                              NO_SUCH_BOOKING)
    result = await live.run("cancel_booking", {"pnr": NO_SUCH_BOOKING}, confirmation=token)
    # Past the token check and on to the flight service, which has no such booking.
    assert result.error_code == "BOOKING_NOT_FOUND"
