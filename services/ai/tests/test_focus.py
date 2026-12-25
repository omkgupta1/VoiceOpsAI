"""
A conversation started from one booking ("Talk to the agent" on a trip).

The agent opens by naming the flight and asking if that's what the call is
about, and the booking stays in its context for the rest of the call. What
must not change: only the customer's own booking can be pinned, and nothing
about it skips the usual lookup and read-back before a change.
"""

from __future__ import annotations

import pytest
from app.api import routes
from app.core import caller as callers
from app.core import focus, persistence
from app.core.caller import Caller

ME = "6f1c2d3e-0000-4000-8000-00000000abcd"
USER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"

TRIP = {
    "pnr": "1P0R3C", "status": "CONFIRMED", "cabin": "ECONOMY", "seat": "18C",
    "is_refundable": True, "flight_number": "AI441", "airline": "Air India",
    "origin": "DEL", "destination": "BOM", "origin_city": "Delhi",
    "destination_city": "Mumbai", "flight_status": "DELAYED", "delay_minutes": 30,
    "departs": "Thursday 10 December at 17:00", "upcoming": True, "refund_status": None,
}


@pytest.fixture
def db(monkeypatch) -> dict:
    """The booking table (mine only), call metadata and recorded turns."""
    state: dict = {"metadata": {}, "turns": []}

    async def lookup(customer_id, pnr):
        return dict(TRIP) if customer_id == ME and pnr.upper() == TRIP["pnr"] else None

    async def set_meta(call_id, key, value):
        state["metadata"][(call_id, key)] = value

    async def next_index(call_id):
        return len([t for t in state["turns"] if t["call_id"] == call_id])

    async def record(**turn):
        state["turns"].append(turn)

    async def pinned(call_id):
        return state["metadata"].get((call_id, focus.METADATA_KEY))

    async def first_name(customer_id):
        return "Imran"

    async def brief(customer_id):
        return "Their bookings: 1P0R3C, 9CS6GU."

    monkeypatch.setattr(focus, "lookup", lookup)
    monkeypatch.setattr(focus, "pinned", pinned)
    monkeypatch.setattr(focus, "first_name", first_name)
    monkeypatch.setattr(persistence, "set_call_metadata", set_meta)
    monkeypatch.setattr(persistence, "next_turn_index", next_index)
    monkeypatch.setattr(persistence, "record_turn", record)
    monkeypatch.setattr(persistence, "customer_brief", brief)
    return state


def test_the_brief_flags_a_fare_that_may_still_be_free_to_cancel() -> None:
    fare = {**TRIP, "is_refundable": False}
    assert "refund_if_cancelled" in focus.brief({**fare, "just_booked": True})
    assert "refund_if_cancelled" not in focus.brief({**fare, "just_booked": False})
    # A refundable fare is refunded either way, so there is nothing to check.
    assert "refund_if_cancelled" not in focus.brief({**TRIP, "just_booked": True})


def test_the_opener_names_the_flight_and_asks() -> None:
    line = focus.opener(TRIP, first_name="Imran")
    assert line.startswith("Hi Imran!")
    assert "Air India flight AI441 (booking 1P0R3C)" in line
    assert "Delhi to Mumbai" in line and "Thursday 10 December at 17:00" in line
    assert line.endswith("Is your question about this flight?")


def test_a_spoken_opener_leaves_out_the_reference() -> None:
    # Six letters and digits are hard to follow by ear; the flight says enough.
    assert "1P0R3C" not in focus.opener(TRIP, spoken=True)


def test_the_brief_keeps_the_usual_checks() -> None:
    text = focus.brief(TRIP)
    assert "1P0R3C" in text and "30 min late" in text and "refundable fare" in text
    # Pinning a booking is not permission to change it.
    assert "get_booking once before changing anything" in text
    assert "explicit yes" in text
    # ...but not to re-check on the "yes" turn, which used to deadlock the gate.
    assert "without looking it up again" in text


async def test_a_new_call_is_pinned_and_opens_with_the_question(db) -> None:
    line = await focus.start("c1", ME, "1p0r3c", spoken=True)
    assert line and line.endswith("Is your question about this flight?")
    assert db["metadata"][("c1", "focus_pnr")] == "1P0R3C"
    assert db["turns"] == [{"call_id": "c1", "turn_index": 0, "speaker": "AGENT",
                            "message": line, "intent": "booking_context"}]


@pytest.mark.parametrize(("customer", "pnr"), [
    (ME, None),            # an ordinary conversation
    (None, "1P0R3C"),      # staff have no bookings of their own
    (ME, "ZZZZZZ"),        # not theirs, or no such booking: same thing
])
async def test_nothing_is_pinned_without_the_customers_own_booking(db, customer, pnr) -> None:
    assert await focus.start("c1", customer, pnr) is None
    assert db["metadata"] == {} and db["turns"] == []


async def test_every_turn_of_a_pinned_call_carries_the_booking(db) -> None:
    assert await focus.brief_for(ME, "c1") == "Their bookings: 1P0R3C, 9CS6GU."
    await focus.start("c1", ME, "1P0R3C")
    text = await focus.brief_for(ME, "c1")
    assert text.startswith("Their bookings") and "started from the customer's booking 1P0R3C" in text
    assert await focus.brief_for(None, "c1") is None


async def test_lookup_refuses_something_that_isnt_a_reference() -> None:
    # Checked before any query is built.
    assert await focus.lookup(ME, "1P0R3C; --") is None


async def test_a_yes_is_answered_knowing_what_was_asked(db, monkeypatch, scripted) -> None:
    """The whole chat path: the opener is in the model's history and its brief."""
    llm = scripted("Great, let me pull up AI441.")
    monkeypatch.setattr(routes, "get_llm", lambda: llm)

    async def open_call(caller, call_id, channel):
        return "c9", True

    async def history(call_id, limit=20):
        return [{"speaker": t["speaker"], "message": t["message"]} for t in db["turns"]]

    async def nothing(**_):
        return None

    async def informed(call_id):
        return set()

    async def position(call_id):
        return None, None

    monkeypatch.setattr(callers, "open_call", open_call)
    monkeypatch.setattr(persistence, "load_history", history)
    monkeypatch.setattr(persistence, "get_informed_bookings", informed)
    monkeypatch.setattr(persistence, "get_flow_position", position)
    monkeypatch.setattr(routes, "_persist", nothing)

    caller = Caller(user=USER, role="USER", customer=ME)
    reply = await routes.turn(
        routes.TurnRequest(message="Yes, it is about this flight.", focus_pnr="1P0R3C"),
        caller=caller,
    )
    assert reply.call_id == "c9"
    seen = llm.seen[0]
    systems = [m.content for m in seen if m.role == "system"]
    assert any("started from the customer's booking 1P0R3C" in s for s in systems)
    said = [(m.role, m.content) for m in seen if m.role != "system"]
    assert said[0][0] == "assistant" and said[0][1].endswith("Is your question about this flight?")
    assert said[-1] == ("user", "Yes, it is about this flight.")
