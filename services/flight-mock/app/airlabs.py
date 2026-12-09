"""
AirLabs — real flight schedules for the routes this service tracks.

The flights table used to hold only what scripts/seed.py invented. With an
AirLabs key set, `app.sync` fills it with genuine departures instead: real
flight numbers, times, delays, gates and terminals. Bookings stay simulated —
no airline exposes passenger records publicly — but they sit on real flights.

Four things about this upstream shape the code:

  * **Most rows are codeshares.** One physical departure appears under every
    airline that sells a seat on it (TG316, AC7440 and NH5944 were one plane at
    DEL). Rows carrying `cs_flight_iata` are marketing numbers for a flight that
    is already in the response, and are dropped.

  * **The response echoes the API key.** Every body carries
    `request.key.api_key` in full. The `request` block is removed the moment a
    body is parsed, before anything can log, store or return it.

  * **The key travels in the query string.** httpx tracing records request URLs,
    so these calls run with HTTP instrumentation suppressed and record their own
    span with safe attributes instead. Otherwise the key would sit in Jaeger.

  * **The free plan is 1,000 queries a month.** Every call is counted in
    Postgres before it is made, against a monthly budget and, for on-demand
    lookups, a daily cap.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import voiceops_telemetry as telemetry

try:
    from opentelemetry.instrumentation.utils import (
        suppress_http_instrumentation as _untraced_http,
    )
except ImportError:  # older instrumentation: suppress everything, which is still safe
    from opentelemetry.instrumentation.utils import (
        suppress_instrumentation as _untraced_http,
    )

from app import errors
from app.config import settings
from app.db import execute, fetch_one

BASE_URL = "https://airlabs.co/api/v9"
TIMEOUT_SEC = 15.0
PROVIDER = "airlabs"

# A flight counts as delayed from 15 minutes — the threshold airlines and
# on-time statistics use. Anything less is noise in an estimate.
DELAY_THRESHOLD_MIN = 15

# Tests swap this for an httpx.MockTransport; production leaves it None.
_transport: httpx.AsyncBaseTransport | None = None

_FLIGHT_NUMBER = re.compile(r"^[A-Z0-9]{2}\d{1,4}[A-Z]?$")

_STATUS = {
    "cancelled": "CANCELLED",
    "diverted": "DIVERTED",
    "redirected": "DIVERTED",
    "landed": "ARRIVED",
    "active": "DEPARTED",
    "en-route": "DEPARTED",
}


@dataclass(slots=True, frozen=True)
class FlightRecord:
    """One operating departure, normalised to the flights table's shape."""

    flight_number: str
    airline_iata: str
    origin: str
    destination: str
    scheduled_departure: datetime
    scheduled_arrival: datetime
    actual_departure: datetime | None
    status: str
    delay_minutes: int
    gate: str | None
    terminal: str | None


# ---------- Parsing (pure, no I/O) ----------


def is_flight_number(value: str) -> bool:
    return bool(_FLIGHT_NUMBER.match(value or ""))


def _utc(value: Any) -> datetime | None:
    """AirLabs UTC times look like "2026-12-09 18:50"."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
    except ValueError:
        return None


def _delay_minutes(row: dict[str, Any], departure: datetime, estimated: datetime | None) -> int:
    reported = row.get("dep_delayed")
    if isinstance(reported, (int, float)) and reported > 0:
        return int(reported)
    # dep_delayed is only filled in close to departure; an estimate later than
    # the schedule says the same thing earlier.
    if estimated is not None and estimated > departure:
        return int((estimated - departure).total_seconds() // 60)
    return 0


def map_status(raw: Any, delay_minutes: int, has_estimate: bool) -> str:
    mapped = _STATUS.get(str(raw or "").strip().lower())
    if mapped:
        return mapped
    if delay_minutes >= DELAY_THRESHOLD_MIN:
        return "DELAYED"
    # An estimate within the threshold is a positive "on time"; no estimate at
    # all only means nobody has said anything yet.
    return "ON_TIME" if has_estimate else "SCHEDULED"


def parse_schedules(rows: Any) -> list[FlightRecord]:
    """Operating flights only, one record per (flight number, departure)."""
    records: list[FlightRecord] = []
    seen: set[tuple[str, datetime]] = set()

    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("cs_flight_iata"):
            continue

        number = str(row.get("flight_iata") or "").strip().upper()
        origin = str(row.get("dep_iata") or "").strip().upper()
        destination = str(row.get("arr_iata") or "").strip().upper()
        departure = _utc(row.get("dep_time_utc"))
        if not is_flight_number(number) or len(origin) != 3 or len(destination) != 3:
            continue
        if departure is None or (number, departure) in seen:
            continue

        arrival = _utc(row.get("arr_time_utc"))
        if arrival is None or arrival <= departure:
            duration = row.get("duration")
            if not isinstance(duration, (int, float)) or duration <= 0:
                continue
            arrival = departure + timedelta(minutes=duration)

        estimated = _utc(row.get("dep_estimated_utc"))
        delay = _delay_minutes(row, departure, estimated)
        seen.add((number, departure))
        records.append(
            FlightRecord(
                flight_number=number,
                airline_iata=str(row.get("airline_iata") or number[:2]).upper(),
                origin=origin,
                destination=destination,
                scheduled_departure=departure,
                scheduled_arrival=arrival,
                actual_departure=_utc(row.get("dep_actual_utc")),
                status=map_status(row.get("status"), delay, estimated is not None),
                delay_minutes=delay,
                gate=(str(row["dep_gate"]).strip() or None) if row.get("dep_gate") else None,
                terminal=(str(row["dep_terminal"]).strip() or None) if row.get("dep_terminal") else None,
            )
        )
    return records


def scrub(body: Any) -> Any:
    """Drop the `request` block, which carries the full API key."""
    if isinstance(body, dict):
        body.pop("request", None)
    return body


def _classify(status_code: int, error: dict[str, Any] | None) -> errors.ServiceError:
    code = str((error or {}).get("code") or "").lower()
    # AirLabs messages are short and do not echo the key, but are cut anyway.
    message = str((error or {}).get("message") or f"AirLabs returned {status_code}")[:200]

    if "api_key" in code or status_code in (401, 403):
        return errors.ServiceError(502, "AIRLABS_AUTH_FAILED", f"AirLabs rejected the key: {message}", False)
    if code == "month_limit_exceeded":
        # Retrying cannot help until the month rolls over.
        return errors.ServiceError(429, "AIRLABS_QUOTA_EXHAUSTED", message, False)
    if code.endswith("limit_exceeded") or status_code == 429:
        return errors.ServiceError(429, "AIRLABS_RATE_LIMITED", message, True)
    if status_code >= 500:
        return errors.ServiceError(503, "AIRLABS_UNAVAILABLE", message, True)
    return errors.ServiceError(502, "AIRLABS_REJECTED", message, False)


# ---------- HTTP ----------


async def _get(method: str, params: dict[str, str]) -> list[dict[str, Any]]:
    key = settings.airlabs_api_key.strip()
    if not key:
        raise errors.ServiceError(
            503, "AIRLABS_NOT_CONFIGURED", "AIRLABS_API_KEY is not set", False
        )

    started = time.perf_counter()
    attributes = {"airlabs.method": method, **{f"airlabs.{k}": v for k, v in params.items()}}
    with telemetry.span(f"airlabs.{method}", attributes=attributes) as current:
        try:
            with _untraced_http():
                async with httpx.AsyncClient(timeout=TIMEOUT_SEC, transport=_transport) as client:
                    response = await client.get(
                        f"{BASE_URL}/{method}", params={**params, "api_key": key}
                    )
        # `from None` on purpose: httpx exceptions can carry the request URL, and
        # with it the key, into a chained traceback.
        except httpx.TimeoutException:
            raise errors.ServiceError(
                504, "AIRLABS_TIMEOUT", "AirLabs did not respond in time", True
            ) from None
        except httpx.HTTPError as exc:
            raise errors.ServiceError(
                503, "AIRLABS_UNAVAILABLE", f"Could not reach AirLabs ({type(exc).__name__})", True
            ) from None

        try:
            body = scrub(response.json())
        except ValueError:
            raise errors.ServiceError(
                502, "AIRLABS_BAD_RESPONSE", "AirLabs returned a body that is not JSON", True
            ) from None

        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict) and str(error.get("code", "")).lower() == "not_found":
            rows: list[dict[str, Any]] = []
        elif error or response.status_code >= 400:
            raise _classify(response.status_code, error if isinstance(error, dict) else None)
        else:
            payload = body.get("response") if isinstance(body, dict) else None
            rows = payload if isinstance(payload, list) else []

        current.set_attribute("airlabs.rows", len(rows))
        current.set_attribute("airlabs.duration_ms", int((time.perf_counter() - started) * 1000))
        return rows


async def fetch_route(origin: str, destination: str) -> list[dict[str, Any]]:
    """Upcoming departures on one route: about ten hours ahead, in one query."""
    return await _get("schedules", {"dep_iata": origin, "arr_iata": destination})


async def fetch_flight(flight_number: str) -> list[dict[str, Any]]:
    return await _get("schedules", {"flight_iata": flight_number})


# ---------- Quota ----------


async def reserve(purpose: str) -> None:
    """
    Count one query before making it, or refuse.

    Counted up front rather than on success: a query that times out may still
    have been charged, and over-counting fails safe where under-counting does not.
    Two concurrent callers can overshoot by one, which the budget's margin under
    the plan's real limit absorbs.
    """
    month = await fetch_one(
        """
        SELECT coalesce(sum(calls), 0) AS used FROM external_api_usage
        WHERE provider = %s AND day >= date_trunc('month', now())::date
        """,
        (PROVIDER,),
    )
    if month and month["used"] >= settings.airlabs_monthly_budget:
        raise errors.ServiceError(
            429, "AIRLABS_BUDGET_EXHAUSTED",
            f"This month's AirLabs budget of {settings.airlabs_monthly_budget} queries is spent",
            False,
        )

    if purpose == "lookup":
        today = await fetch_one(
            """
            SELECT coalesce(sum(calls), 0) AS used FROM external_api_usage
            WHERE provider = %s AND day = current_date AND purpose = 'lookup'
            """,
            (PROVIDER,),
        )
        if today and today["used"] >= settings.airlabs_lookup_daily_limit:
            raise errors.ServiceError(
                429, "AIRLABS_LOOKUP_LIMIT",
                "Today's allowance of live lookups for untracked flights is used up",
                False,
            )

    await execute(
        """
        INSERT INTO external_api_usage (provider, day, purpose, calls)
        VALUES (%s, current_date, %s, 1)
        ON CONFLICT (provider, day, purpose)
        DO UPDATE SET calls = external_api_usage.calls + 1
        """,
        (PROVIDER, purpose),
    )


async def usage() -> dict[str, Any]:
    row = await fetch_one(
        """
        SELECT
          coalesce(sum(calls) FILTER (WHERE day >= date_trunc('month', now())::date), 0) AS month,
          coalesce(sum(calls) FILTER (WHERE day >= date_trunc('month', now())::date
                                        AND purpose = 'sync'), 0) AS month_sync,
          coalesce(sum(calls) FILTER (WHERE day = current_date AND purpose = 'lookup'), 0)
            AS today_lookups
        FROM external_api_usage WHERE provider = %s
        """,
        (PROVIDER,),
    )
    used = int(row["month"]) if row else 0
    return {
        "month_used": used,
        "month_budget": settings.airlabs_monthly_budget,
        "month_remaining": max(0, settings.airlabs_monthly_budget - used),
        "month_sync": int(row["month_sync"]) if row else 0,
        "today_lookups": int(row["today_lookups"]) if row else 0,
        "lookup_daily_limit": settings.airlabs_lookup_daily_limit,
    }
