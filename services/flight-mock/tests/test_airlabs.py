"""
AirLabs parsing and client behaviour — no network, no database.

The parsing tests pin down what a real response looks like after normalisation.
The client tests pin down the two ways this integration could quietly leak the
API key: in the response body AirLabs echoes back, and in the request URL that
HTTP tracing would otherwise record.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from app import airlabs, errors
from app.config import settings
from opentelemetry.instrumentation.utils import is_http_instrumentation_enabled

KEY = "test-key-5e1b-6abe"


def row(**overrides):
    """One operating departure, shaped like an AirLabs schedules row."""
    base = {
        "airline_iata": "6E", "flight_iata": "6E820", "dep_iata": "DEL", "arr_iata": "BLR",
        "dep_time_utc": "2026-12-09 21:15", "arr_time_utc": "2026-12-10 00:05",
        "dep_estimated_utc": None, "dep_actual_utc": None, "dep_delayed": None,
        "dep_gate": "D38", "dep_terminal": "1", "status": "scheduled", "duration": 170,
        "cs_flight_iata": None,
    }
    return base | overrides


# ---------- parsing ----------


def test_codeshares_are_dropped_and_operating_flights_kept():
    rows = [
        row(flight_iata="TG316", airline_iata="TG"),
        row(flight_iata="AC7440", airline_iata="AC", cs_flight_iata="TG316"),
        row(flight_iata="NH5944", airline_iata="NH", cs_flight_iata="TG316"),
    ]
    assert [r.flight_number for r in airlabs.parse_schedules(rows)] == ["TG316"]


@pytest.mark.parametrize(
    ("raw", "delay", "has_estimate", "expected"),
    [
        ("active", 0, True, "DEPARTED"),
        ("en-route", 0, True, "DEPARTED"),
        ("landed", 0, True, "ARRIVED"),
        ("cancelled", 0, False, "CANCELLED"),
        ("diverted", 0, True, "DIVERTED"),
        ("scheduled", 25, True, "DELAYED"),
        ("scheduled", 14, True, "ON_TIME"),
        ("scheduled", 0, False, "SCHEDULED"),
        (None, 0, False, "SCHEDULED"),
    ],
)
def test_status_mapping(raw, delay, has_estimate, expected):
    assert airlabs.map_status(raw, delay, has_estimate) == expected


def test_delay_comes_from_the_estimate_when_not_reported():
    [record] = airlabs.parse_schedules([row(dep_estimated_utc="2026-12-09 21:55")])
    assert record.delay_minutes == 40
    assert record.status == "DELAYED"


def test_reported_delay_wins_over_the_estimate():
    [record] = airlabs.parse_schedules(
        [row(dep_estimated_utc="2026-12-09 21:20", dep_delayed=30)]
    )
    assert record.delay_minutes == 30


def test_times_are_utc_and_fields_map_through():
    [record] = airlabs.parse_schedules([row()])
    assert record.scheduled_departure == datetime(2026, 12, 9, 21, 15, tzinfo=UTC)
    assert record.scheduled_arrival == datetime(2026, 12, 10, 0, 5, tzinfo=UTC)
    assert (record.origin, record.destination, record.gate, record.terminal) == (
        "DEL", "BLR", "D38", "1",
    )


def test_missing_arrival_falls_back_to_duration_and_bad_rows_are_skipped():
    rows = [
        row(flight_iata="AI2573", arr_time_utc=None, duration=130),
        row(flight_iata="AI2975", arr_time_utc=None, duration=None),  # no way to place it
        row(flight_iata="not a flight"),
        row(flight_iata="AI1", dep_time_utc="garbage"),
        "not even a dict",
    ]
    records = airlabs.parse_schedules(rows)
    assert [r.flight_number for r in records] == ["AI2573"]
    assert records[0].scheduled_arrival == datetime(2026, 12, 9, 23, 25, tzinfo=UTC)


def test_the_same_departure_twice_is_kept_once():
    assert len(airlabs.parse_schedules([row(), row()])) == 1


# ---------- client ----------


@pytest.fixture
def transport(monkeypatch):
    """Install a fake AirLabs; returns the list of requests it saw."""
    seen: dict[str, object] = {"requests": [], "traced": []}

    def install(handler):
        def wrapped(request: httpx.Request) -> httpx.Response:
            seen["requests"].append(request)
            # Recorded inside the request: if HTTP instrumentation were enabled
            # here, the URL — key included — would become a span attribute.
            seen["traced"].append(is_http_instrumentation_enabled())
            return handler(request)

        monkeypatch.setattr(airlabs, "_transport", httpx.MockTransport(wrapped))
        return seen

    monkeypatch.setattr(settings, "airlabs_api_key", KEY)
    return install


async def test_the_echoed_key_never_leaves_the_client(transport):
    seen = transport(
        lambda request: httpx.Response(
            200,
            json={
                "request": {"key": {"api_key": KEY, "type": "free"}, "params": {"api_key": KEY}},
                "response": [row()],
            },
        )
    )
    rows = await airlabs.fetch_route("DEL", "BLR")

    assert rows == [row()]
    assert KEY not in repr(rows)
    request = seen["requests"][0]
    assert request.url.params["api_key"] == KEY  # it is sent...
    assert request.url.params["dep_iata"] == "DEL"
    assert seen["traced"] == [False]  # ...but never inside a traced HTTP call


def test_scrub_removes_the_request_block():
    body = {"request": {"key": {"api_key": KEY}}, "response": []}
    assert airlabs.scrub(body) == {"response": []}


@pytest.mark.parametrize(
    ("status", "body", "code", "retryable"),
    [
        (200, {"error": {"code": "month_limit_exceeded", "message": "Monthly limit"}},
         "AIRLABS_QUOTA_EXHAUSTED", False),
        (200, {"error": {"code": "minute_limit_exceeded", "message": "Slow down"}},
         "AIRLABS_RATE_LIMITED", True),
        (200, {"error": {"code": "unknown_api_key", "message": "Unknown key"}},
         "AIRLABS_AUTH_FAILED", False),
        (503, {"error": {"code": "internal", "message": "down"}}, "AIRLABS_UNAVAILABLE", True),
        (400, {"error": {"code": "wrong_params", "message": "bad"}}, "AIRLABS_REJECTED", False),
    ],
)
async def test_upstream_errors_are_classified(transport, status, body, code, retryable):
    transport(lambda request: httpx.Response(status, json=body | {"request": {"key": KEY}}))
    with pytest.raises(errors.ServiceError) as caught:
        await airlabs.fetch_route("DEL", "BOM")
    assert caught.value.code == code
    assert caught.value.retryable is retryable
    assert KEY not in str(caught.value.detail)


async def test_not_found_is_an_empty_answer_not_an_error(transport):
    transport(lambda request: httpx.Response(200, json={"error": {"code": "not_found"}}))
    assert await airlabs.fetch_flight("XX999") == []


async def test_a_body_that_is_not_json_is_retryable(transport):
    transport(lambda request: httpx.Response(200, text="<html>gateway</html>"))
    with pytest.raises(errors.ServiceError) as caught:
        await airlabs.fetch_route("DEL", "BOM")
    assert caught.value.code == "AIRLABS_BAD_RESPONSE"
    assert caught.value.retryable is True


async def test_network_errors_do_not_carry_the_url(transport):
    def explode(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed to connect to {request.url}", request=request)

    transport(explode)
    with pytest.raises(errors.ServiceError) as caught:
        await airlabs.fetch_route("DEL", "BOM")
    assert caught.value.code == "AIRLABS_UNAVAILABLE"
    assert KEY not in str(caught.value.detail)
    # `from None`: the original exception, URL and all, is not chained on.
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


async def test_no_key_configured_fails_without_calling_out(monkeypatch):
    monkeypatch.setattr(settings, "airlabs_api_key", "")
    with pytest.raises(errors.ServiceError) as caught:
        await airlabs.fetch_route("DEL", "BOM")
    assert caught.value.code == "AIRLABS_NOT_CONFIGURED"


def test_data_source_follows_the_key(monkeypatch):
    monkeypatch.setattr(settings, "flight_data_source", "")
    monkeypatch.setattr(settings, "airlabs_api_key", "")
    assert settings.data_source == "seed"
    monkeypatch.setattr(settings, "airlabs_api_key", KEY)
    assert settings.data_source == "airlabs"
    monkeypatch.setattr(settings, "flight_data_source", "seed")
    assert settings.data_source == "seed"


def test_routes_parse_and_ignore_junk(monkeypatch):
    monkeypatch.setattr(settings, "airlabs_routes", "del-bom, BOM-DEL ,nonsense,DEL-")
    assert settings.routes == [("DEL", "BOM"), ("BOM", "DEL")]


# ---------- local times ----------


def test_spoken_times_use_the_airport_clock():
    from app.localtime import spoken

    moment = datetime(2026, 12, 10, 0, 30, tzinfo=UTC)
    assert spoken(moment, "Asia/Kolkata") == "Thu 10 Dec, 06:00 IST"
    # OpenFlights still uses the pre-2019 alias for India; it must resolve too.
    assert spoken(moment, "Asia/Calcutta") == "Thu 10 Dec, 06:00 IST"
    assert spoken(moment, None) == "Thu 10 Dec, 00:30 UTC"
    assert spoken(moment, "Not/AZone") == "Thu 10 Dec, 00:30 UTC"
    assert spoken(None, "Asia/Kolkata") is None
