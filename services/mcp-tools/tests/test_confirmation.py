"""The confirmation token: what the gate signs and this server checks."""

from __future__ import annotations

from app.confirmation import TEST_VECTOR, mint, verify

# Literal, not read from TEST_VECTOR: a format change must fail here even if the
# module's own vector was updated with it. The AI service asserts the same string.
KNOWN_TOKEN = "v2.1800000000.76055e0d6f95c4c749c6b0c2ebffd6c077f981c439d6b59b12bb669e46fe5874"


def test_known_answer_shared_with_the_ai_service() -> None:
    v = TEST_VECTOR
    assert v["token"] == KNOWN_TOKEN
    assert mint(v["secret"], v["tool"], v["pnr"], customer=v["customer"],
                expires=v["expires"]) == KNOWN_TOKEN


def test_a_fresh_token_verifies() -> None:
    token = mint("s", "cancel_booking", "K4TQ2B", now=1000)
    assert verify("s", token, "cancel_booking", "k4tq 2b", now=1010) is None


def test_a_token_is_bound_to_its_tool_and_booking() -> None:
    token = mint("s", "cancel_booking", "K4TQ2B", now=1000)
    assert verify("s", token, "reschedule_booking", "K4TQ2B", now=1010) is not None
    assert verify("s", token, "cancel_booking", "X1Y5M7", now=1010) is not None


def test_a_token_expires() -> None:
    token = mint("s", "cancel_booking", "K4TQ2B", now=1000)
    assert "expired" in verify("s", token, "cancel_booking", "K4TQ2B", now=1000 + 61)


def test_a_token_signed_with_another_key_is_refused() -> None:
    token = mint("other", "cancel_booking", "K4TQ2B", now=1000)
    assert verify("s", token, "cancel_booking", "K4TQ2B", now=1010) is not None


def test_missing_and_malformed_tokens_are_refused() -> None:
    for token in (None, "", "garbage", "v1.notanumber.abc", "v2.9999999999.abc"):
        assert verify("s", token, "cancel_booking", "K4TQ2B", now=1000) is not None


def test_without_a_key_nothing_verifies() -> None:
    token = mint("", "cancel_booking", "K4TQ2B", now=1000)
    assert verify("", token, "cancel_booking", "K4TQ2B", now=1010) is not None
