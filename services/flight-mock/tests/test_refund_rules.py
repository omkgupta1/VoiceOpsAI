"""
What cancelling refunds, and that the quote and the cancellation agree.

No database: the endpoint tests hand the router a row and record what it writes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app import errors
from app.refund_rules import is_domestic, refund_on_cancel
from app.routers import bookings

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
HOUR, DAY, SECOND = timedelta(hours=1), timedelta(days=1), timedelta(seconds=1)


def decide(*, booked_ago, notice, refundable=False, domestic=True):
    booked = NOW - booked_ago
    return refund_on_cancel(is_refundable=refundable, booked_at=booked,
                            departure=booked + notice, domestic=domestic, now=NOW)


@pytest.mark.parametrize(
    ("booked_ago", "notice", "domestic", "refunded"),
    [
        (1 * HOUR, 30 * DAY, True, True),
        (48 * HOUR, 30 * DAY, True, True),             # the last moment of the window
        (48 * HOUR + SECOND, 30 * DAY, True, False),
        (1 * HOUR, 7 * DAY, True, True),               # exactly enough notice
        (1 * HOUR, 7 * DAY - SECOND, True, False),
        (1 * HOUR, 14 * DAY, False, False),            # enough at home, not abroad
        (1 * HOUR, 15 * DAY, False, True),
        (1 * HOUR, 15 * DAY - SECOND, False, False),
    ],
)
def test_the_48_hour_window_on_a_non_refundable_fare(booked_ago, notice, domestic, refunded):
    decision = decide(booked_ago=booked_ago, notice=notice, domestic=domestic)
    assert decision.full_refund is refunded
    assert decision.reason == ("FREE_CANCELLATION_48H" if refunded else "NON_REFUNDABLE_FARE")


def test_a_refundable_fare_does_not_need_the_window():
    decision = decide(booked_ago=40 * DAY, notice=41 * DAY, refundable=True)
    assert (decision.full_refund, decision.reason) == (True, "REFUNDABLE_FARE")
    assert decision.free_until is None


def test_an_airport_without_a_country_gets_the_stricter_rule():
    assert is_domestic("India", "India")
    assert not is_domestic("India", "Nepal")
    assert not is_domestic("India", None)
    assert not is_domestic(None, None)


# ---------- through the endpoints ----------


def row(*, booked_ago=1 * HOUR, leaves_in=30 * DAY, refundable=False, status="CONFIRMED"):
    now = datetime.now(UTC)
    departure = now + leaves_in
    return {
        "id": "b1", "pnr": "K4TQ2B", "status": status, "seat": "4A", "cabin": "ECONOMY",
        "fare_amount": 6420, "currency": "INR", "is_refundable": refundable,
        "booked_at": now - booked_ago, "cancelled_at": None,
        "full_name": "Meera Joshi", "phone": None, "email": None,
        "flight_id": "f1", "flight_number": "6E6814", "airline": "6E",
        "origin": "DEL", "destination": "BOM", "origin_city": "Delhi",
        "destination_city": "Mumbai", "origin_country": "India",
        "destination_country": "India", "origin_tz": "Asia/Kolkata",
        "destination_tz": "Asia/Kolkata", "scheduled_departure": departure,
        "scheduled_arrival": departure + 2 * HOUR, "flight_status": "SCHEDULED",
        "delay_minutes": 0, "gate": None, "terminal": None,
    }


@pytest.fixture
def backend(monkeypatch):
    """Serves one booking and records every write."""
    state = {"row": row(), "writes": []}

    async def fetch_one(_sql, _params):
        return state["row"]

    async def execute(sql, params):
        state["writes"].append(" ".join(sql.split()))
        if "INSERT INTO refunds" in sql:
            return {"reference": params[1], "amount": params[2], "currency": params[3],
                    "status": "PENDING", "requested_at": datetime.now(UTC)}
        return None

    monkeypatch.setattr(bookings, "fetch_one", fetch_one)
    monkeypatch.setattr(bookings, "execute", execute)
    return state


@pytest.mark.parametrize(
    ("booking", "amount", "reason"),
    [
        (row(refundable=True, booked_ago=20 * DAY), 6420.0, "REFUNDABLE_FARE"),
        (row(), 6420.0, "FREE_CANCELLATION_48H"),
        (row(booked_ago=3 * DAY), 0.0, "NON_REFUNDABLE_FARE"),
        (row(leaves_in=2 * DAY), 0.0, "NON_REFUNDABLE_FARE"),
    ],
)
async def test_the_refund_quoted_is_the_refund_made(backend, booking, amount, reason):
    backend["row"] = booking

    quoted = (await bookings.get_booking("K4TQ2B", None))["refund_if_cancelled"]
    assert (quoted["amount"], quoted["reason"]) == (amount, reason)
    assert bool(quoted["free_cancellation_until"]) is (reason == "FREE_CANCELLATION_48H")

    cancelled = await bookings.cancel_booking("K4TQ2B", None)
    made = cancelled["refund"]["amount"] if cancelled["refund"] else 0.0
    assert made == amount
    assert any("INSERT INTO refunds" in w for w in backend["writes"]) is bool(amount)


async def test_no_refund_is_quoted_for_a_booking_that_cannot_be_cancelled(backend):
    backend["row"] = row(refundable=True, leaves_in=1 * HOUR)
    assert (await bookings.get_booking("K4TQ2B", None))["refund_if_cancelled"] is None
    with pytest.raises(errors.ServiceError):
        await bookings.cancel_booking("K4TQ2B", None)
    assert backend["writes"] == []

    backend["row"] = row(refundable=True, status="CANCELLED")
    assert (await bookings.get_booking("K4TQ2B", None))["refund_if_cancelled"] is None
