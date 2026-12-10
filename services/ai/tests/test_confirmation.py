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
KNOWN_TOKEN = "v2.1800000000.76055e0d6f95c4c749c6b0c2ebffd6c077f981c439d6b59b12bb669e46fe5874"

SERVER_COPY = Path(__file__).resolve().parents[2] / "mcp-tools" / "app" / "confirmation.py"
CLIENT_COPY = Path(__file__).resolve().parents[1] / "app" / "tools" / "confirmation.py"


def _code(path: Path) -> str:
    """The module without its docstring, which rightly differs between the copies."""
    text = path.read_text()
    return text.split('"""', 2)[2]


def test_known_answer_shared_with_the_tool_server() -> None:
    assert mint("test-secret", "cancel_booking", "k4tq 2b", customer="6f1c2d3e-0000-4000-8000-00000000abcd",
                expires=1_800_000_000) == KNOWN_TOKEN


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


def test_a_token_is_bound_to_the_customer_it_was_minted_for() -> None:
    mine = mint("s", "cancel_booking", "K4TQ2B", customer="aaaa", now=1000)
    assert verify("s", mine, "cancel_booking", "K4TQ2B", customer="AAAA", now=1010) is None
    # Replayed without the scope (as staff), or for another customer: refused.
    assert verify("s", mine, "cancel_booking", "K4TQ2B", now=1010) is not None
    assert verify("s", mine, "cancel_booking", "K4TQ2B", customer="bbbb", now=1010) is not None
    staff = mint("s", "cancel_booking", "K4TQ2B", now=1000)
    assert verify("s", staff, "cancel_booking", "K4TQ2B", customer="aaaa", now=1010) is not None
