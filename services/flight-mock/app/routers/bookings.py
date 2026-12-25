"""
Booking lookup, cancellation and rescheduling — overview §4.

The eligibility rules here matter more than they look. They are what makes the
voice agent's confirmation gate meaningful: an agent that cannot be told "no"
by the backend will happily cancel something it should not have.
"""

from __future__ import annotations

import random
import string
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Header
from pydantic import BaseModel

from app import errors
from app.config import settings
from app.db import execute, fetch_all, fetch_one
from app.localtime import spoken
from app.refund_rules import RefundDecision, is_domestic, refund_on_cancel

router = APIRouter(prefix="/v1/bookings", tags=["bookings"])

BOOKING_SELECT = """
    SELECT b.id, b.pnr, b.status, b.seat, b.cabin, b.fare_amount, b.currency,
           b.is_refundable, b.booked_at, b.cancelled_at,
           c.full_name, c.phone, c.email,
           f.id AS flight_id, f.flight_number, f.airline, f.origin, f.destination,
           f.scheduled_departure, f.scheduled_arrival, f.status AS flight_status,
           f.delay_minutes, f.gate, f.terminal,
           o.city AS origin_city, d.city AS destination_city,
           o.timezone AS origin_tz, d.timezone AS destination_tz,
           o.country AS origin_country, d.country AS destination_country
    FROM bookings b
    JOIN customers c ON c.id = b.customer_id
    JOIN flights   f ON f.id = b.flight_id
    LEFT JOIN airports o ON o.iata = f.origin
    LEFT JOIN airports d ON d.iata = f.destination
    WHERE upper(b.pnr) = upper(%s)
      AND (%s::uuid IS NULL OR b.customer_id = %s::uuid)
"""

# Who is asking, when it's a customer (set by the tool server from the
# logged-in customer). Absent for staff and for background jobs, who may see
# any booking. A booking that isn't theirs is "not found", never "forbidden":
# saying it exists would let anyone probe which references are real.
CustomerScope = Header(None, alias="X-VoiceOps-Customer")


# Closer to departure than this, a flight is not offered as an alternative.
RESCHEDULE_MIN_HOURS = 3


class RescheduleRequest(BaseModel):
    flight_id: str


def _cancellation_cutoff(now: datetime) -> datetime:
    """Bookings departing before this can no longer be cancelled."""
    return now + timedelta(hours=settings.cancellation_cutoff_hours)


def _refund_decision(row: dict, now: datetime) -> RefundDecision:
    return refund_on_cancel(
        is_refundable=row["is_refundable"],
        booked_at=row["booked_at"],
        departure=row["scheduled_departure"],
        domestic=is_domestic(row["origin_country"], row["destination_country"]),
        now=now,
    )


def _refund_if_cancelled(row: dict, now: datetime) -> dict | None:
    """What cancelling right now would refund. None when it can't be cancelled."""
    if (row["status"] not in ("CONFIRMED", "RESCHEDULED")
            or row["scheduled_departure"] < _cancellation_cutoff(now)):
        return None
    decision = _refund_decision(row, now)
    return {
        "amount": float(row["fare_amount"]) if decision.full_refund else 0.0,
        "reason": decision.reason,
        "free_cancellation_until": (
            spoken(decision.free_until, row["origin_tz"]) if decision.free_until else None
        ),
    }


def _shape(row: dict) -> dict:
    return {
        "pnr": row["pnr"],
        "status": row["status"],
        "seat": row["seat"],
        "cabin": row["cabin"],
        "fare_amount": float(row["fare_amount"]),
        "currency": row["currency"],
        "is_refundable": row["is_refundable"],
        "refund_if_cancelled": _refund_if_cancelled(row, datetime.now(UTC)),
        "booked_at": row["booked_at"],
        "cancelled_at": row["cancelled_at"],
        "passenger": {
            "name": row["full_name"],
            "phone": row["phone"],
            "email": row["email"],
        },
        "flight": {
            "id": str(row["flight_id"]),
            "flight_number": row["flight_number"],
            "airline": row["airline"],
            "origin": row["origin"],
            "destination": row["destination"],
            "origin_city": row["origin_city"],
            "destination_city": row["destination_city"],
            "scheduled_departure": row["scheduled_departure"],
            "scheduled_arrival": row["scheduled_arrival"],
            "departure_local": spoken(row["scheduled_departure"], row["origin_tz"]),
            "arrival_local": spoken(row["scheduled_arrival"], row["destination_tz"]),
            "status": row["flight_status"],
            "delay_minutes": row["delay_minutes"],
            "gate": row["gate"],
            "terminal": row["terminal"],
        },
    }


def _scope(customer: str | None) -> str | None:
    if not customer:
        return None
    try:
        return str(uuid.UUID(customer))
    except ValueError:
        raise errors.invalid_identifier("X-VoiceOps-Customer", customer) from None


async def _load(pnr: str, customer: str | None = None) -> dict:
    scope = _scope(customer)
    row = await fetch_one(BOOKING_SELECT, (pnr, scope, scope))
    if row is None:
        raise errors.booking_not_found(pnr)
    return row


@router.get("/{pnr}")
async def get_booking(pnr: str, customer: str | None = CustomerScope) -> dict:
    return _shape(await _load(pnr, customer))


@router.post("/{pnr}/cancel")
async def cancel_booking(pnr: str, customer: str | None = CustomerScope) -> dict:
    row = await _load(pnr, customer)

    if row["status"] == "CANCELLED":
        raise errors.already_cancelled(pnr)
    if row["status"] == "COMPLETED":
        raise errors.not_cancellable("This booking has already been flown and cannot be cancelled")

    # Cancelling minutes before departure is not something a voice agent should
    # be able to do unsupervised, so the backend refuses it outright.
    now = datetime.now(UTC)
    if row["scheduled_departure"] < _cancellation_cutoff(now):
        raise errors.not_cancellable(
            f"Cancellation closes {settings.cancellation_cutoff_hours} hours before departure"
        )

    decision = _refund_decision(row, now)
    await execute(
        "UPDATE bookings SET status='CANCELLED', cancelled_at=%s WHERE id=%s",
        (now, row["id"]),
    )

    refund = None
    if decision.full_refund:
        reference = "RF" + "".join(random.choices(string.digits, k=6))
        created = await execute(
            """
            INSERT INTO refunds (booking_id, reference, amount, currency, status)
            VALUES (%s, %s, %s, %s, 'PENDING')
            RETURNING reference, amount, currency, status, requested_at
            """,
            (row["id"], reference, row["fare_amount"], row["currency"]),
        )
        refund = {
            "reference": created["reference"],
            "amount": float(created["amount"]),
            "currency": created["currency"],
            "status": created["status"],
            "requested_at": created["requested_at"],
        }

    return {
        "pnr": row["pnr"],
        "status": "CANCELLED",
        "cancelled_at": now,
        "refund": refund,
        "message": (
            "Booking cancelled. A refund has been initiated."
            if refund
            else "Booking cancelled. This fare is non-refundable, so no refund applies."
        ),
    }


@router.get("/{pnr}/reschedule-options")
async def reschedule_options(pnr: str, customer: str | None = CustomerScope) -> dict:
    row = await _load(pnr, customer)

    if row["status"] != "CONFIRMED":
        raise errors.not_reschedulable(f"A booking in state {row['status']} cannot be rescheduled")

    # Same route and same airline. With real schedules a route is served by
    # several carriers, and an Air India ticket cannot be moved onto IndiGo.
    options = await fetch_all(
        """
        SELECT id, flight_number, airline, origin, destination,
               scheduled_departure, scheduled_arrival, status
        FROM flights
        WHERE origin = %s AND destination = %s AND airline = %s
          AND id <> %s
          AND scheduled_departure > now() + make_interval(hours => %s)
          AND status NOT IN ('CANCELLED', 'DIVERTED')
        ORDER BY scheduled_departure
        LIMIT 5
        """,
        (row["origin"], row["destination"], row["airline"], row["flight_id"],
         RESCHEDULE_MIN_HOURS),
    )
    if not options:
        raise errors.no_alternatives(pnr)

    return {
        "pnr": row["pnr"],
        "current_flight": {
            "flight_number": row["flight_number"],
            "scheduled_departure": row["scheduled_departure"],
            "departure_local": spoken(row["scheduled_departure"], row["origin_tz"]),
        },
        # Every option is on the booking's route, so its airports' clocks apply.
        "options": [
            {
                "flight_id": str(o["id"]),
                "flight_number": o["flight_number"],
                "airline": o["airline"],
                "origin": o["origin"],
                "destination": o["destination"],
                "scheduled_departure": o["scheduled_departure"],
                "scheduled_arrival": o["scheduled_arrival"],
                "departure_local": spoken(o["scheduled_departure"], row["origin_tz"]),
                "arrival_local": spoken(o["scheduled_arrival"], row["destination_tz"]),
                "status": o["status"],
            }
            for o in options
        ],
    }


@router.post("/{pnr}/reschedule")
async def reschedule_booking(
    pnr: str, body: RescheduleRequest, customer: str | None = CustomerScope,
) -> dict:
    row = await _load(pnr, customer)

    if row["status"] != "CONFIRMED":
        raise errors.not_reschedulable(f"A booking in state {row['status']} cannot be rescheduled")

    # Validate before the query. Passing a flight number here raises deep inside
    # psycopg and surfaces as a 500 — which a retry engine reads as "transient"
    # and retries forever, when in fact the request can never succeed.
    try:
        uuid.UUID(body.flight_id)
    except ValueError:
        raise errors.invalid_identifier("flight_id", body.flight_id) from None

    target = await fetch_one(
        """
        SELECT id, flight_number, airline, origin, destination,
               scheduled_departure, scheduled_arrival, status
        FROM flights WHERE id = %s
        """,
        (body.flight_id,),
    )
    if target is None:
        raise errors.flight_not_found(body.flight_id)

    # Rescheduling changes when you fly, never where. Letting a voice agent
    # silently move someone to a different city would be a real incident.
    if (target["origin"], target["destination"]) != (row["origin"], row["destination"]):
        raise errors.not_reschedulable("The replacement flight must serve the same route")
    if target["airline"] != row["airline"]:
        raise errors.not_reschedulable("The replacement flight must be operated by the same airline")
    if target["status"] in ("CANCELLED", "DIVERTED"):
        raise errors.not_reschedulable("The replacement flight is not operating")
    if target["scheduled_departure"] <= datetime.now(UTC):
        raise errors.not_reschedulable("The replacement flight has already departed")

    await execute(
        "UPDATE bookings SET flight_id=%s, status='RESCHEDULED' WHERE id=%s",
        (target["id"], row["id"]),
    )

    return {
        "pnr": row["pnr"],
        "status": "RESCHEDULED",
        "previous_flight": {
            "flight_number": row["flight_number"],
            "scheduled_departure": row["scheduled_departure"],
            "departure_local": spoken(row["scheduled_departure"], row["origin_tz"]),
        },
        "new_flight": {
            "flight_id": str(target["id"]),
            "flight_number": target["flight_number"],
            "scheduled_departure": target["scheduled_departure"],
            "scheduled_arrival": target["scheduled_arrival"],
            "departure_local": spoken(target["scheduled_departure"], row["origin_tz"]),
            "arrival_local": spoken(target["scheduled_arrival"], row["destination_tz"]),
        },
        "message": f"Booking moved to {target['flight_number']}.",
    }
