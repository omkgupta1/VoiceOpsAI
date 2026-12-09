"""
Times as a passenger says them: local to the airport, in words.

The API stores and returns UTC, which is right for machines and wrong for a
voice agent. Given "2026-12-10T00:30:00Z" the model read out "12:30 AM" for a
flight leaving Mumbai at 06:00 IST. Each time field therefore gets a sibling
already converted to the airport's own clock and formatted for speech, so the
model repeats a fact instead of doing timezone arithmetic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def spoken(moment: datetime | None, timezone: str | None) -> str | None:
    """e.g. "Thu 10 Dec, 06:00 IST" — None stays None."""
    if moment is None:
        return None
    try:
        zone = ZoneInfo(timezone) if timezone else UTC
    except (ZoneInfoNotFoundError, ValueError):
        zone = UTC
    local = moment.astimezone(zone)
    return f"{local.strftime('%a %d %b, %H:%M')} {local.tzname() or 'UTC'}"
