"""
The confirmation token the gate signs, and the tool server checks.

`app/tools/confirmation.py` is a copy of `services/mcp-tools/app/confirmation.py`.
Two guards keep the copies equal: a known-answer token asserted literally in both
suites, and (in a full checkout) a direct comparison of the code.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from app.tools.confirmation import mint, verify

# Literal, not imported from the module: a format change must fail this test
# even if whoever made it also updated the module's own TEST_VECTOR.
KNOWN_TOKEN = "v1.1800000000.5a2d6dbfa3e5f14c088320b2ee21e1546bc70307a15d326b4480f901b1077540"

SERVER_COPY = Path(__file__).resolve().parents[2] / "mcp-tools" / "app" / "confirmation.py"
CLIENT_COPY = Path(__file__).resolve().parents[1] / "app" / "tools" / "confirmation.py"


def _code(path: Path) -> str:
    """The module without its docstring, which rightly differs between the copies."""
    text = path.read_text()
    return text.split('"""', 2)[2]


def test_known_answer_shared_with_the_tool_server() -> None:
    assert mint("test-secret", "cancel_booking", "k4tq 2b", expires=1_800_000_000) == KNOWN_TOKEN


@pytest.mark.skipif(not SERVER_COPY.exists(), reason="mcp-tools is not in this checkout")
def test_the_code_is_identical_to_the_tool_servers_copy() -> None:
    assert _code(CLIENT_COPY) == _code(SERVER_COPY)


def test_what_is_signed_verifies_and_nothing_else_does() -> None:
    token = mint("s", "cancel_booking", "K4TQ2B", now=1000)
    assert verify("s", token, "cancel_booking", "k4tq 2b", now=1010) is None
    assert verify("s", token, "reschedule_booking", "K4TQ2B", now=1010) is not None
    assert verify("s", token, "cancel_booking", "X1Y5M7", now=1010) is not None
    assert verify("other", token, "cancel_booking", "K4TQ2B", now=1010) is not None
    assert "expired" in verify("s", token, "cancel_booking", "K4TQ2B", now=1061)
