"""
Real flights into the flights table, and simulated bookings onto them.

`run_sync` is called by the worker's `sync_flights` job three times a day (and
by `make sync-flights`). One AirLabs query per route returns roughly the next
ten hours of departures, so three syncs a day keep the table continuously ahead
of the clock — which is also what keeps cancel and reschedule demonstrable: the
seeded flights went stale within a week, and every booking became uncancellable.

The sync is idempotent end to end:

  * Flights upsert on (flight_number, scheduled_departure).
  * Bookings are only ever added to a flight that has none, and how many it gets
    is decided by a random generator seeded from the flight itself, so re-running
    a sync, or reseeding customers, converges on the same state.
"""

from __future__ import annotations

import asyncio
import random
import string
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from app import airlabs, errors
from app.airlabs import FlightRecord
from app.config import settings
from app.db import connection, fetch_all, fetch_one

# OpenFlights, where the airlines table comes from, predates several Indian
# carriers and has since re-used some of their codes. These names win.
AIRLINE_NAMES = {
    "AI": "Air India",
    "IX": "Air India Express",
    "6E": "IndiGo",
    "QP": "Akasa Air",
    "SG": "SpiceJet",
    "UK": "Vistara",
    "I5": "AIX Connect",
    "9I": "Alliance Air",
    "S5": "Star Air",
    "G8": "Go First",
}

# How many simulated bookings a newly seen flight gets: most get none, which is
# realistic for a demo customer base of a dozen people.
_BOOKINGS_PER_FLIGHT = ([0, 1, 2], [55, 35, 10])
# Only flights far enough out to still be cancellable and reschedulable.
_BOOKABLE_AFTER = timedelta(hours=3)

# Untracked flight numbers we already asked AirLabs about and got nothing for.
# In memory on purpose: forgetting on restart costs one query, not correctness.
_NOT_FOUND_TTL = 3600.0
_not_found: dict[str, float] = {}

_UPSERT = """
    INSERT INTO flights (flight_number, airline, origin, destination,
                         scheduled_departure, scheduled_arrival, actual_departure,
                         status, delay_minutes, gate, terminal, source, synced_at)
    VALUES (%s, coalesce(%s, (SELECT name FROM airlines WHERE iata = %s), %s),
            %s, %s, %s, %s, %s, %s::flight_status, %s, %s, %s, 'airlabs', now())
    ON CONFLICT (flight_number, scheduled_departure) DO UPDATE SET
        airline           = EXCLUDED.airline,
        origin            = EXCLUDED.origin,
        destination       = EXCLUDED.destination,
        scheduled_arrival = EXCLUDED.scheduled_arrival,
        actual_departure  = coalesce(EXCLUDED.actual_departure, flights.actual_departure),
        status            = EXCLUDED.status,
        delay_minutes     = EXCLUDED.delay_minutes,
        gate              = coalesce(EXCLUDED.gate, flights.gate),
        terminal          = coalesce(EXCLUDED.terminal, flights.terminal),
        source            = 'airlabs',
        synced_at         = now()
    RETURNING (xmax = 0) AS inserted
"""


async def _upsert(conn, record: FlightRecord) -> bool:
    cur = await conn.execute(
        _UPSERT,
        (
            record.flight_number,
            AIRLINE_NAMES.get(record.airline_iata), record.airline_iata, record.airline_iata,
            record.origin, record.destination,
            record.scheduled_departure, record.scheduled_arrival, record.actual_departure,
            record.status, record.delay_minutes, record.gate, record.terminal,
        ),
    )
    row = await cur.fetchone()
    return bool(row and row["inserted"])


async def _housekeep(conn) -> dict[str, int]:
    """
    Settle flights the upstream has stopped reporting.

    A sync only sees the next ten hours, so a flight last seen as "scheduled"
    never gets told it left. Left alone, a status lookup the next morning would
    report yesterday's departure as on time.
    """
    departed = await conn.execute(
        """
        UPDATE flights SET status = 'DEPARTED'
        WHERE source = 'airlabs'
          AND status IN ('SCHEDULED', 'ON_TIME', 'DELAYED', 'BOARDING')
          AND scheduled_departure + make_interval(mins => delay_minutes) < now() - interval '1 hour'
        """
    )
    arrived = await conn.execute(
        """
        UPDATE flights SET status = 'ARRIVED'
        WHERE source = 'airlabs' AND status = 'DEPARTED'
          AND scheduled_arrival + make_interval(mins => delay_minutes) < now() - interval '1 hour'
        """
    )
    completed = await conn.execute(
        """
        UPDATE bookings b SET status = 'COMPLETED'
        FROM flights f
        WHERE b.flight_id = f.id AND f.source = 'airlabs'
          AND b.status IN ('CONFIRMED', 'RESCHEDULED')
          AND f.status IN ('DEPARTED', 'ARRIVED')
        """
    )
    return {
        "flights_marked_departed": departed.rowcount,
        "flights_marked_arrived": arrived.rowcount,
        "bookings_completed": completed.rowcount,
    }


async def _add_bookings(conn, *, departing_after: timedelta = _BOOKABLE_AFTER) -> dict[str, Any]:
    """
    Simulated bookings on real flights that do not have any yet.

    By default only flights still far enough off to be cancelled or moved. The
    demo reset passes a negative offset to rebook the last few days as well, so
    the "past trips" tab isn't empty the morning after.
    """
    customers = [
        row["id"]
        for row in await (await conn.execute("SELECT id FROM customers ORDER BY phone")).fetchall()
    ]
    # Unevenly, so the demo accounts differ: some customers fly a lot, some
    # rarely. Weight by position, the same every run.
    weights = _customer_weights(len(customers))
    if not customers:
        return {"bookings_created": 0, "note": "no customers yet — run `make seed`"}

    cur = await conn.execute(
        """
        SELECT f.id, f.flight_number, f.scheduled_departure
        FROM flights f
        WHERE f.source = 'airlabs'
          AND f.scheduled_departure > now() + %s
          AND f.status NOT IN ('CANCELLED', 'DIVERTED')
          AND NOT EXISTS (SELECT 1 FROM bookings b WHERE b.flight_id = f.id)
        """,
        (departing_after,),
    )
    created = 0
    for flight in await cur.fetchall():
        # Seeded from the flight, so the same flight always gets the same answer.
        rng = random.Random(f"{flight['flight_number']}|{flight['scheduled_departure'].isoformat()}")
        count = rng.choices(*_BOOKINGS_PER_FLIGHT)[0]
        for _ in range(count):
            customer = rng.choices(customers, weights=weights)[0]
            created += await _insert_booking(conn, rng, flight["id"], customer)
    return {"bookings_created": created}


def _customer_weights(count: int) -> list[int]:
    """1, 2, 3 … shuffled by a fixed seed: frequent and rare flyers, stable across runs."""
    weights = list(range(1, count + 1))
    random.Random("voiceops-customers").shuffle(weights)
    return weights


async def _insert_booking(conn, rng: random.Random, flight_id: Any, customer_id: Any) -> int:
    cabin = rng.choices(["ECONOMY", "PREMIUM", "BUSINESS"], weights=[80, 14, 6])[0]
    fare = rng.uniform(3500, 12000) * {"ECONOMY": 1.0, "PREMIUM": 1.6, "BUSINESS": 3.0}[cabin]
    for _ in range(5):  # a PNR collision is rare; five tries makes it vanishing
        pnr = "".join(rng.choices(string.ascii_uppercase + string.digits, k=6))
        cur = await conn.execute(
            """
            INSERT INTO bookings (pnr, customer_id, flight_id, status, seat, cabin,
                                  fare_amount, is_refundable, booked_at)
            VALUES (%s, %s, %s, 'CONFIRMED', %s, %s, %s, %s, %s)
            ON CONFLICT (pnr) DO NOTHING
            RETURNING id
            """,
            (
                pnr, customer_id, flight_id,
                f"{rng.randint(1, 32)}{rng.choice('ABCDEF')}", cabin, round(fare, 2),
                rng.random() < 0.45,
                datetime.now(UTC) - timedelta(days=rng.randint(1, 45)),
            ),
        )
        if await cur.fetchone():
            return 1
    return 0


async def _fetch_route(origin: str, destination: str) -> dict[str, Any]:
    route = f"{origin}-{destination}"
    try:
        await airlabs.reserve("sync")
        rows = await airlabs.fetch_route(origin, destination)
    except errors.ServiceError as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return {"route": route, "error": exc.code, "message": detail.get("message"),
                "retryable": exc.retryable, "status_code": exc.status_code}
    records = airlabs.parse_schedules(rows)
    return {"route": route, "rows": len(rows), "records": records}


async def run_sync() -> dict[str, Any]:
    if settings.data_source != "airlabs":
        return {"source": settings.data_source, "skipped": True,
                "reason": "FLIGHT_DATA_SOURCE is seed — set AIRLABS_API_KEY to sync real flights"}

    started = time.perf_counter()
    results = await asyncio.gather(*(_fetch_route(o, d) for o, d in settings.routes))
    failed = [r for r in results if "error" in r]
    if results and len(failed) == len(results):
        # Nothing landed. Surface the first failure so the job's retry policy can
        # read it; a partial failure is a success with the gaps reported instead,
        # because retrying it would re-spend quota on the routes that worked.
        first = failed[0]
        raise errors.ServiceError(
            first["status_code"], first["error"],
            f"Every route failed; first: {first['message']}", first["retryable"],
        )

    upserted = inserted = 0
    async with connection() as conn, conn.transaction():
        for result in results:
            for record in result.get("records", []):
                inserted += await _upsert(conn, record)
                upserted += 1
        housekeeping = await _housekeep(conn)
        bookings = await _add_bookings(conn)

    return {
        "source": "airlabs",
        "skipped": False,
        "routes": [
            {k: v for k, v in r.items() if k != "records"}
            | ({"flights": len(r["records"])} if "records" in r else {})
            for r in results
        ],
        "flights_upserted": upserted,
        "flights_new": inserted,
        **housekeeping,
        **bookings,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "usage": await airlabs.usage(),
    }


async def restock(past_days: int = 14) -> dict[str, Any]:
    """
    Put the simulated bookings back after a demo reset deleted them.

    Spends nothing: no AirLabs query, only the flights already stored. Bookings
    are generated from each flight's own seed, so a restock recreates the same
    bookings, PNRs included, that the syncs originally made. Flights that have
    already flown get theirs marked COMPLETED by the same housekeeping a sync runs.
    """
    async with connection() as conn, conn.transaction():
        bookings = await _add_bookings(conn, departing_after=-timedelta(days=past_days))
        housekeeping = await _housekeep(conn)
    return {**bookings, **housekeeping}


async def lookup_flight(flight_number: str) -> bool:
    """
    Fetch one untracked flight on demand and store it. True if it now exists.

    Only called when a caller asks about a flight the sync has not seen. Stored
    like any synced flight, so the second question about it costs nothing.
    """
    if settings.data_source != "airlabs" or not airlabs.is_flight_number(flight_number):
        return False
    if _not_found.get(flight_number, 0.0) > time.time():
        return False

    await airlabs.reserve("lookup")
    records = [
        r for r in airlabs.parse_schedules(await airlabs.fetch_flight(flight_number))
        if r.flight_number == flight_number
    ]
    if not records:
        _not_found[flight_number] = time.time() + _NOT_FOUND_TTL
        return False

    async with connection() as conn, conn.transaction():
        for record in records:
            await _upsert(conn, record)
    return True


async def status() -> dict[str, Any]:
    summary = await fetch_one(
        """
        SELECT max(synced_at) AS last_synced_at,
               count(*) FILTER (WHERE source = 'airlabs' AND scheduled_departure > now()) AS upcoming_real,
               count(*) FILTER (WHERE source = 'seed') AS seeded
        FROM flights
        """
    )
    bookable = await fetch_all(
        """
        SELECT f.origin || '-' || f.destination AS route, count(DISTINCT b.id) AS bookings
        FROM flights f JOIN bookings b ON b.flight_id = f.id
        WHERE f.source = 'airlabs' AND b.status = 'CONFIRMED'
          AND f.scheduled_departure > now() + interval '2 hours'
        GROUP BY 1 ORDER BY 1
        """
    )
    return {
        "source": settings.data_source,
        "routes": [f"{o}-{d}" for o, d in settings.routes],
        "last_synced_at": summary["last_synced_at"] if summary else None,
        "upcoming_real_flights": summary["upcoming_real"] if summary else 0,
        "seeded_flights": summary["seeded"] if summary else 0,
        "cancellable_bookings_by_route": {r["route"]: r["bookings"] for r in bookable},
        "usage": await airlabs.usage() if settings.data_source == "airlabs" else None,
    }
