"""
A conversation started from one booking.

When a customer taps "Talk to the agent" on a trip, the call starts *about*
that booking: the agent opens by naming the flight and asking whether that's
what they're calling about, and from then on the booking is in its context, so
a "yes" is enough and nobody has to read a reference aloud.

What this does not do is skip a safety check. The booking is looked up scoped
to the signed-in customer (someone else's PNR is simply ignored), the agent is
still told to fetch it with `get_booking` (which is what the confirmation gate
watches), and any change is still read back and needs an explicit yes.

The opening line is written here, not by the model: it is the same every time,
costs no LLM round trip, and is saved as the agent's first turn, so the model
sees exactly what it asked when the answer is "yes".
"""

from __future__ import annotations

import re
from typing import Any

from app.core import persistence

METADATA_KEY = "focus_pnr"
_PNR = re.compile(r"^[A-Z0-9]{6}$")


async def lookup(customer_id: str, pnr: str) -> dict[str, Any] | None:
    """The booking, if it is this customer's. Anyone else's is just None."""
    pnr = pnr.strip().upper()
    if not _PNR.match(pnr):
        return None
    async with persistence._connection() as conn:
        return await (
            await conn.execute(
                """
                SELECT b.pnr, b.status, b.cabin, b.seat, b.is_refundable,
                       b.booked_at > now() - interval '48 hours' AS just_booked,
                       f.flight_number, coalesce(al.name, f.airline) AS airline,
                       f.origin, f.destination,
                       coalesce(o.city, f.origin) AS origin_city,
                       coalesce(d.city, f.destination) AS destination_city,
                       f.status AS flight_status, f.delay_minutes,
                       to_char(f.scheduled_departure AT TIME ZONE 'Asia/Kolkata',
                               'FMDay FMDD FMMonth "at" HH24:MI') AS departs,
                       f.scheduled_departure > now() AS upcoming,
                       r.status AS refund_status
                  FROM bookings b
                  JOIN flights f ON f.id = b.flight_id
                  LEFT JOIN airlines al ON al.iata = f.airline
                  LEFT JOIN airports o ON o.iata = f.origin
                  LEFT JOIN airports d ON d.iata = f.destination
                  LEFT JOIN LATERAL (SELECT status FROM refunds WHERE booking_id = b.id
                                      ORDER BY requested_at DESC LIMIT 1) r ON true
                 WHERE b.pnr = %s AND b.customer_id = %s
                """,
                (pnr, customer_id),
            )
        ).fetchone()


def opener(trip: dict[str, Any], *, first_name: str | None = None, spoken: bool = False) -> str:
    """
    The agent's first words. Spoken calls leave out the booking reference: six
    letters and digits are hard to follow by ear, and the flight and route
    already say which trip it is.
    """
    hello = f"Hi {first_name}! " if first_name else "Hi! "
    reference = "" if spoken else f" (booking {trip['pnr']})"
    when = "departs" if trip["upcoming"] else "departed"
    return (
        f"{hello}I can see you've come from your {trip['airline']} flight "
        f"{trip['flight_number']}{reference}, {trip['origin_city']} to "
        f"{trip['destination_city']}, which {when} on {trip['departs']}. "
        "Is your question about this flight?"
    )


def brief(trip: dict[str, Any]) -> str:
    """What the model is told about the booking, every turn of the call."""
    facts = [
        f"{trip['airline']} {trip['flight_number']}",
        f"{trip['origin']} ({trip['origin_city']}) to {trip['destination']} ({trip['destination_city']})",
        f"departs {trip['departs']} IST",
        f"booking {trip['status']}",
        f"flight {trip['flight_status']}"
        + (f", {trip['delay_minutes']} min late" if trip.get("delay_minutes") else ""),
        f"{trip['cabin'].lower()} seat {trip['seat'] or 'unassigned'}",
        "refundable fare" if trip["is_refundable"] else "non-refundable fare",
    ]
    if trip.get("just_booked") and not trip["is_refundable"]:
        # The 48-hour rule may still refund it in full. The flight service
        # decides that, so point at its answer rather than repeat the rule here.
        facts.append("booked in the last 48 hours, so get_booking's refund_if_cancelled "
                     "says whether cancelling is free")
    if trip.get("refund_status") and trip["refund_status"] != "NOT_REQUESTED":
        facts.append(f"refund {trip['refund_status']}")
    pnr = trip["pnr"]
    return (
        f"This conversation was started from the customer's booking {pnr}: "
        f"{'; '.join(facts)}. You opened by asking whether their question is about this "
        f"flight. If they say yes, or simply go on to ask about it, then {pnr} is the "
        "booking they mean: use it for every lookup and change without asking them for "
        f"the reference. Look it up with get_booking once before changing anything, "
        "read the cancellation or change back and wait for an explicit yes, exactly as "
        "usual. When they say yes, make the change straight away without looking it "
        "up again. If they say no, ask what they need help with and carry on as normal."
    )


async def start(call_id: str, customer_id: str | None, pnr: str | None,
                *, spoken: bool = False) -> str | None:
    """
    Pin a new call to a booking and say the opening line.

    Returns the opener, or None when there is nothing to focus on (no PNR, a
    staff caller, or a booking that isn't theirs): the call then starts as any
    other would.
    """
    if not pnr or not customer_id:
        return None
    trip = await lookup(customer_id, pnr)
    if trip is None:
        return None
    line = opener(trip, first_name=await first_name(customer_id), spoken=spoken)
    await persistence.set_call_metadata(call_id, METADATA_KEY, trip["pnr"])
    await persistence.record_turn(
        call_id=call_id, turn_index=await persistence.next_turn_index(call_id),
        speaker="AGENT", message=line, intent="booking_context",
    )
    return line


async def first_name(customer_id: str) -> str | None:
    async with persistence._connection() as conn:
        person = await (
            await conn.execute("SELECT full_name FROM customers WHERE id = %s", (customer_id,))
        ).fetchone()
    return ((person or {}).get("full_name") or "").split(" ")[0] or None


async def pinned(call_id: str) -> str | None:
    """The booking this call is about, if it was started from one."""
    async with persistence._connection() as conn:
        row = await (
            await conn.execute(
                "SELECT metadata ->> %s AS pnr FROM calls WHERE id = %s", (METADATA_KEY, call_id))
        ).fetchone()
    return (row or {}).get("pnr")


async def brief_for(customer_id: str | None, call_id: str) -> str | None:
    """The customer brief, plus the pinned booking when there is one."""
    if not customer_id:
        return None
    base = await persistence.customer_brief(customer_id)
    pnr = await pinned(call_id)
    trip = await lookup(customer_id, pnr) if pnr else None
    if trip is None:
        return base
    return f"{base}\n\n{brief(trip)}" if base else brief(trip)
