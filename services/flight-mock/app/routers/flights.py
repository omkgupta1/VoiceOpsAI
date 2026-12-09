"""Flight status lookup — the CHECK_FLIGHT_STATUS workflow (overview §4)."""

from __future__ import annotations

import re
from datetime import timedelta

from fastapi import APIRouter

from app import errors, sync
from app.db import fetch_one
from app.localtime import spoken

router = APIRouter(prefix="/v1/flights", tags=["flights"])

_NOISE = re.compile(r"[\s\-.,_]+")

_STATUS_SELECT = """
    SELECT f.flight_number, f.airline, f.origin, f.destination,
           o.city AS origin_city, d.city AS destination_city,
           o.timezone AS origin_tz, d.timezone AS destination_tz,
           f.scheduled_departure, f.scheduled_arrival,
           f.actual_departure, f.actual_arrival,
           f.status, f.delay_minutes, f.gate, f.terminal,
           f.source, f.synced_at
    FROM flights f
    LEFT JOIN airports o ON o.iata = f.origin
    LEFT JOIN airports d ON d.iata = f.destination
    WHERE upper(f.flight_number) = upper(%s)
    -- A flight number repeats daily, so "the" flight is ambiguous. Callers mean
    -- the one nearest to now: today's departure, not last Tuesday's.
    ORDER BY abs(extract(epoch FROM (f.scheduled_departure - now())))
    LIMIT 1
"""


@router.get("/{flight_number}/status")
async def flight_status(flight_number: str) -> dict:
    number = _NOISE.sub("", flight_number).upper()
    row = await fetch_one(_STATUS_SELECT, (number,))

    # Not one we track. With real data configured, ask AirLabs once; the answer
    # is stored, so asking again is free.
    if row is None and await sync.lookup_flight(number):
        row = await fetch_one(_STATUS_SELECT, (number,))
    if row is None:
        raise errors.flight_not_found(flight_number)

    estimated = row["scheduled_departure"]
    if row["delay_minutes"]:
        estimated = estimated + timedelta(minutes=row["delay_minutes"])

    return {
        "flight_number": row["flight_number"],
        "airline": row["airline"],
        "origin": row["origin"],
        "destination": row["destination"],
        # City names come from the airports table, so the model never has to
        # expand a code itself — it once turned CCU (Kolkata) into "Cochin".
        "origin_city": row["origin_city"],
        "destination_city": row["destination_city"],
        "status": row["status"],
        "scheduled_departure": row["scheduled_departure"],
        "estimated_departure": estimated,
        "scheduled_arrival": row["scheduled_arrival"],
        # The same instants on each airport's own clock, ready to be said aloud.
        "departure_local": spoken(row["scheduled_departure"], row["origin_tz"]),
        "estimated_departure_local": spoken(estimated, row["origin_tz"]),
        "arrival_local": spoken(row["scheduled_arrival"], row["destination_tz"]),
        "delay_minutes": row["delay_minutes"],
        "gate": row["gate"],
        "terminal": row["terminal"],
        # Where the answer came from and how fresh it is. A real "on time" synced
        # six hours ago is a weaker claim than one synced two minutes ago.
        "data_source": "AirLabs (live schedule)" if row["source"] == "airlabs" else "simulated",
        "last_updated": row["synced_at"],
    }
