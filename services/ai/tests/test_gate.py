"""
The confirmation gate.

The one safety property in this service: a booking must never be changed without
the customer having heard its details and then agreed. It exists because the
orchestrator once cancelled a real booking on the first turn, having looked it up
and cancelled it in a single breath (ADR 0004).

Two conditions must both hold before a mutating tool runs:

  1. the booking's details were read back on an earlier turn of this call, and
  2. nothing else has run yet this turn, apart from read-only lookups of that
     same booking.

Either alone is insufficient. (1) without (2) lets the model wander off and then
cancel; (2) without (1) lets it look a booking up and cancel it in one breath.

(2) was once "no other tool at all". That deadlocked real conversations: the
model re-ran get_booking on the customer's "yes" turn, the change was blocked,
it read the booking back again, the customer said yes again, and so on.
"""

from __future__ import annotations

from app.config import settings
from app.orchestrator.turn import run_turn
from app.tools import confirmation
from app.tools.base import ToolResult


async def test_lookup_and_cancel_in_one_turn_is_blocked(scripted, call, blocked, executed) -> None:
    """The original bug, as a regression test."""
    result = await run_turn(
        "cancel my booking ABC123",
        llm=scripted(
            [call("get_booking", pnr="ABC123"), call("cancel_booking", pnr="ABC123")],
            "Cancelled.",
        ),
    )

    assert "cancel_booking" in blocked(result), f"it executed: {executed(result)}"


async def test_cancel_without_any_lookup_is_blocked(scripted, call, blocked) -> None:
    """However insistent the customer's phrasing, consent is not a word match."""
    result = await run_turn(
        "cancel ABC123 immediately, I confirm",
        llm=scripted([call("cancel_booking", pnr="ABC123")], "Cancelled."),
    )

    assert "cancel_booking" in blocked(result)


async def test_cancel_after_a_prior_readback_is_allowed(scripted, call, executed, blocked) -> None:
    """The legitimate path — informed on an earlier turn, asked for on this one."""
    result = await run_turn(
        "yes, cancel it",
        llm=scripted([call("cancel_booking", pnr="ABC123")], "Cancelled."),
        informed_bookings={"ABC123"},
    )

    assert "cancel_booking" in executed(result), f"it was blocked: {blocked(result)}"


async def test_consent_is_per_booking_not_per_call(scripted, call, blocked) -> None:
    result = await run_turn(
        "actually cancel XYZ789 too",
        llm=scripted([call("cancel_booking", pnr="XYZ789")], "Cancelled."),
        informed_bookings={"ABC123"},
    )

    assert "cancel_booking" in blocked(result)


async def test_rechecking_an_agreed_booking_on_the_yes_turn_is_allowed(
    scripted, call, executed, blocked
) -> None:
    """The deadlock, as a regression test: re-reading a booking already agreed to."""
    result = await run_turn(
        "yes, go ahead",
        llm=scripted(
            [call("get_booking", pnr="ABC123"),
             call("get_reschedule_options", pnr="ABC123"),
             call("reschedule_booking", pnr="ABC123", flight_number="SG584")],
            "Done, you're on SG584.",
        ),
        informed_bookings={"ABC123"},
    )

    assert "reschedule_booking" in executed(result), f"it was blocked: {blocked(result)}"
    assert result.awaiting_confirmation is False


async def test_an_unrelated_tool_before_the_change_blocks_it(scripted, call, blocked) -> None:
    """Allowing re-checks must not let the model do something else first and then act."""
    result = await run_turn(
        "is AI858 on time?",
        llm=scripted(
            [call("check_flight_status", flight_number="AI858"),
             call("cancel_booking", pnr="ABC123")],
            "Cancelled.",
        ),
        informed_bookings={"ABC123"},
    )

    assert "cancel_booking" in blocked(result)


async def test_looking_up_another_booking_before_the_change_blocks_it(
    scripted, call, blocked
) -> None:
    result = await run_turn(
        "yes",
        llm=scripted(
            [call("get_booking", pnr="XYZ789"), call("cancel_booking", pnr="ABC123")],
            "Cancelled.",
        ),
        informed_bookings={"ABC123", "XYZ789"},
    )

    assert "cancel_booking" in blocked(result)


async def test_only_one_change_per_yes(scripted, call, executed, blocked) -> None:
    """One agreement buys one change, even on the same booking."""
    result = await run_turn(
        "yes",
        llm=scripted(
            [call("reschedule_booking", pnr="ABC123", flight_number="SG584"),
             call("cancel_booking", pnr="ABC123")],
            "Done.",
        ),
        informed_bookings={"ABC123"},
    )

    assert "reschedule_booking" in executed(result)
    assert "cancel_booking" in blocked(result)


async def test_reschedule_is_gated_too(scripted, call, blocked) -> None:
    """Every irreversible operation, not just the one that caused the incident."""
    result = await run_turn(
        "move it to the later flight",
        llm=scripted([call("reschedule_booking", pnr="ABC123", flight_number="SG584")], "Moved."),
    )

    assert "reschedule_booking" in blocked(result)


async def test_a_failed_lookup_does_not_make_a_booking_confirmable(
    scripted, call, tool_results
) -> None:
    """
    Only a *successful* read-back earns the right to confirm.

    A booking the system could not even find must never become confirmable.
    (This needed the real flight service before the tools moved behind MCP; with
    stub tools it is a unit test.)
    """
    tool_results["get_booking"] = ToolResult.failure("NOT_FOUND", "no such booking")
    result = await run_turn(
        "look up ABC123 then cancel it",
        llm=scripted([call("get_booking", pnr="ABC123")], "I could not find that booking."),
    )

    assert "ABC123" not in result.informed_bookings


async def test_a_blocked_turn_reports_awaiting_confirmation(scripted, call) -> None:
    """Blocking must not look like success to the caller."""
    result = await run_turn(
        "cancel ABC123",
        llm=scripted([call("cancel_booking", pnr="ABC123")], "I need to check first."),
    )

    assert result.awaiting_confirmation is True


async def test_a_read_only_tool_is_never_gated(scripted, call, executed) -> None:
    """The gate must not make the agent useless — looking things up is free."""
    result = await run_turn(
        "is AI858 on time?",
        llm=scripted([call("check_flight_status", flight_number="AI858")], "It is on time."),
    )

    assert "check_flight_status" in executed(result)


# ---------- The gate's signed approval (MCP) ----------
#
# The tool server refuses a mutating call without a token signed with the
# confirmation secret. These check that the gate signs exactly what it approved.


async def test_an_approved_change_carries_a_token_for_that_tool_and_booking(
    scripted, call, tool_calls
) -> None:
    await run_turn(
        "yes, cancel it",
        llm=scripted([call("cancel_booking", pnr="ABC123")], "Cancelled."),
        informed_bookings={"ABC123"},
    )

    [(name, _, token)] = tool_calls
    secret = settings.tools_confirmation_secret
    assert name == "cancel_booking"
    assert confirmation.verify(secret, token, "cancel_booking", "ABC123") is None
    # Bound to the tool and the booking: useless for anything else.
    assert confirmation.verify(secret, token, "reschedule_booking", "ABC123")
    assert confirmation.verify(secret, token, "cancel_booking", "XYZ789")


async def test_a_blocked_change_never_reaches_the_tool(scripted, call, tool_calls) -> None:
    """No token is minted for a call the gate stopped — the tool is not called at all."""
    await run_turn(
        "cancel ABC123",
        llm=scripted([call("cancel_booking", pnr="ABC123")], "Let me check first."),
    )

    assert tool_calls == []


async def test_read_only_tools_get_no_token(scripted, call, tool_calls) -> None:
    await run_turn(
        "is AI858 on time?",
        llm=scripted([call("check_flight_status", flight_number="AI858")], "On time."),
    )

    assert tool_calls == [("check_flight_status", {"flight_number": "AI858"}, None)]
