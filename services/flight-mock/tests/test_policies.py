"""
The written policies say what this service does.

The agent reads customers these files and then acts through this service. If one
changes without the other, it promises something that won't happen, so the numbers
the code enforces are asserted here against the text.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from app import refund_rules
from app.config import Settings
from app.routers import bookings

POLICIES = Path(__file__).resolve().parents[3] / "policies"
FILES = sorted(p for p in POLICIES.glob("*.md") if p.name != "README.md")
HEADING = re.compile(r"^## ([A-Z]{3}-\d+) (\S.*)$")


def sections() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in FILES:
        for block in re.split(r"(?m)^(?=## )", path.read_text())[1:]:
            heading, _, body = block.partition("\n")
            match = HEADING.match(heading)
            assert match, f"{path.name}: section without an ID: {heading!r}"
            assert match[1] not in found, f"{match[1]} is used twice"
            found[match[1]] = body.strip()
    return found


SECTIONS = sections()
# The shipped default, not whatever this machine's .env overrides it with.
CUTOFF = Settings.model_fields["cancellation_cutoff_hours"].default


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_every_file_has_a_title_and_an_effective_date(path):
    front = path.read_text().split("---")[1]
    assert re.search(r"(?m)^title: \S", front)
    assert re.search(r"(?m)^effective: \d{4}-\d{2}-\d{2}$", front)


def test_a_section_is_short_enough_to_retrieve_and_quote_whole():
    assert len(SECTIONS) >= 30
    for section, body in SECTIONS.items():
        assert 0 < len(body.split()) <= 120, section


@pytest.mark.parametrize(
    ("section", "phrase"),
    [
        ("CAN-2", f"up to {CUTOFF} hours before"),
        ("CAN-5", f"at least {CUTOFF} hours before"),
        ("CAN-3", f"within {refund_rules.FREE_CANCELLATION_HOURS} hours of booking"),
        ("CAN-3", f"at least {refund_rules.DOMESTIC_MIN_DAYS} days after you booked"),
        ("CAN-3", f"at least {refund_rules.INTERNATIONAL_MIN_DAYS} days after for an international"),
        ("RES-4", f"at least {bookings.RESCHEDULE_MIN_HOURS} hours from now"),
    ],
)
def test_the_numbers_match_the_code(section, phrase):
    assert phrase in SECTIONS[section]
