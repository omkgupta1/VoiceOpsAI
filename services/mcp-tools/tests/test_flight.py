"""
Handler behaviour that needs no MCP at all: identifier clean-up and the mapping
of the flight service's answers onto a ToolResult. Moved from the AI service's
test_tools.py with the handlers themselves.
"""

from __future__ import annotations

import pytest
from app import flight
from app.flight import _EXPECTED_KEYS, _normalise_identifier


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("AI858", "AI858"),
        # Whisper reliably splits alphanumerics. Measured on both model sizes,
        # so it is a property of the task rather than of one model.
        ("AI 858", "AI858"),
        ("ai 858", "AI858"),
        ("AI-858", "AI858"),
        ("AI.858", "AI858"),
        ("A I 8 5 8", "AI858"),
        ("  6e 597  ", "6E597"),
        ("UYO-57P", "UYO57P"),
        ("uyo 57 p", "UYO57P"),
    ],
)
def test_transcription_noise_is_stripped(heard: str, expected: str) -> None:
    assert _normalise_identifier(heard) == expected


def test_normalisation_does_not_invent_characters() -> None:
    """Only separators are removed; correcting letters would find someone else's flight."""
    assert _normalise_identifier("AI859") == "AI859"
    assert _normalise_identifier("") == ""


def test_every_shape_validated_names_at_least_one_key() -> None:
    """An empty expected-key set would make the malformed-response check pass anything."""
    for shape, keys in _EXPECTED_KEYS.items():
        assert keys, f"shape '{shape}' validates nothing"


async def test_a_successful_lookup(flight_service) -> None:
    flight_service({("GET", "/v1/bookings/K4TQ2B"): (200, {"pnr": "K4TQ2B", "status": "CONFIRMED"})})

    result = await flight.get_booking("k4tq 2b")

    assert result.ok and result.data["pnr"] == "K4TQ2B"


async def test_the_error_envelope_and_its_retryable_flag_survive(flight_service) -> None:
    flight_service({("GET", "/v1/flights/AI1/status"): (
        503, {"error": {"code": "UPSTREAM_DOWN", "message": "down", "retryable": True}})})

    result = await flight.check_flight_status("AI1")

    assert (result.ok, result.error_code, result.retryable) == (False, "UPSTREAM_DOWN", True)


async def test_a_wrong_shaped_body_is_malformed_and_retryable(flight_service) -> None:
    # The chaos engine's `corrupt` scenario: HTTP 200, wrong shape.
    flight_service({("GET", "/v1/bookings/K4TQ2B"): (200, {"unexpected": True})})

    result = await flight.get_booking("K4TQ2B")

    assert (result.error_code, result.retryable) == ("MALFORMED_RESPONSE", True)


async def test_reschedule_resolves_the_spoken_flight_number_to_an_id(flight_service) -> None:
    calls = flight_service({
        ("GET", "/v1/bookings/K4TQ2B/reschedule-options"): (
            200, {"options": [{"flight_number": "6E2134", "flight_id": "f-1"}]}),
        ("POST", "/v1/bookings/K4TQ2B/reschedule"): (
            200, {"pnr": "K4TQ2B", "status": "RESCHEDULED"}),
    })

    result = await flight.reschedule_booking("K4TQ2B", "6E 2134")

    assert result.ok
    assert calls[-1] == ("POST", "/v1/bookings/K4TQ2B/reschedule")


async def test_reschedule_to_a_flight_that_is_not_an_option_is_refused(flight_service) -> None:
    flight_service({("GET", "/v1/bookings/K4TQ2B/reschedule-options"): (
        200, {"options": [{"flight_number": "6E2134", "flight_id": "f-1"}]})})

    result = await flight.reschedule_booking("K4TQ2B", "SG584")

    assert result.error_code == "FLIGHT_NOT_AN_OPTION"
