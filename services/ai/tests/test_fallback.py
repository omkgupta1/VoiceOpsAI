"""
The fallback model, and what a turn does when the model fails part-way.

Both exist because of one observed failure: on Groq's free tier a 429 arrived on
the call that writes the reply, *after* a reschedule had run. The booking moved,
the customer heard an error, and the transcript had no record of the turn.
"""

from __future__ import annotations

import pytest
from app.orchestrator.turn import _FALLBACK_REPLY, run_turn
from app.providers.base import LLMResponse, Message, ProviderError, ToolCall, ToolSpec
from app.providers.llm.fallback import MAX_COOLDOWN_SEC, MAX_WAIT_SEC, FallbackLLM
from app.tools.base import ToolResult, registry

# ---------- Doubles ----------


class StubLLM:
    """Answers, or raises, from a script; counts how often it was asked."""

    name = "groq"

    def __init__(self, model: str, *script: str | ProviderError) -> None:
        self.model = model
        self.script = list(script)
        self.calls = 0

    async def complete(
        self, messages: list[Message], tools: list[ToolSpec] | None = None
    ) -> LLMResponse:
        self.calls += 1
        step = self.script.pop(0) if self.script else "ok"
        if isinstance(step, ProviderError):
            raise step
        return LLMResponse(content=step, tool_calls=[], provider=self.name,
                           model=self.model, duration_ms=1)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def rate_limited(retry_after: float | None = 30.0) -> ProviderError:
    return ProviderError("groq", "Rate limited", retryable=True, code="RATE_LIMITED",
                         retry_after=retry_after)


class Sleeps:
    """Records pauses instead of taking them."""

    def __init__(self) -> None:
        self.taken: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.taken.append(seconds)


def _pair(primary_script=(), fallback_script=(), clock=None, sleep=None):
    primary = StubLLM("openai/gpt-oss-120b", *primary_script)
    fallback = StubLLM("openai/gpt-oss-20b", *fallback_script)
    llm = FallbackLLM(primary, fallback, clock=clock or Clock(), sleep=sleep or Sleeps())
    return primary, fallback, llm


# ---------- The fallback model ----------


async def test_primary_answers_when_it_can():
    _, fallback, llm = _pair(["from primary"])

    response = await llm.complete([], None)

    assert (response.content, response.model) == ("from primary", "openai/gpt-oss-120b")
    assert fallback.calls == 0


async def test_rate_limit_falls_back_and_says_which_model_answered():
    _, _, llm = _pair([rate_limited()], ["from fallback"])

    response = await llm.complete([], None)

    assert response.content == "from fallback"
    # The response names the model that answered, not the one configured, so
    # the transcript and the trace attribute the answer correctly.
    assert response.model == "openai/gpt-oss-20b"


async def test_after_a_429_the_primary_is_skipped_until_retry_after():
    clock = Clock()
    primary, fallback, llm = _pair([rate_limited(30.0)], [], clock=clock)

    await llm.complete([], None)          # primary 429s, fallback answers
    clock.now += 10
    await llm.complete([], None)          # inside the window: straight to fallback
    assert (primary.calls, fallback.calls) == (1, 2)

    clock.now += 25                       # window over
    await llm.complete([], None)
    assert (primary.calls, fallback.calls) == (2, 2)


async def test_cooldown_is_capped_whatever_the_provider_asks():
    # A daily-limit 429 can ask for hours; the primary must be retried sooner.
    clock = Clock()
    primary, _, llm = _pair([rate_limited(6 * 3600)], [], clock=clock)

    await llm.complete([], None)
    clock.now += MAX_COOLDOWN_SEC + 1
    await llm.complete([], None)

    assert primary.calls == 2


@pytest.mark.parametrize("code", ["SERVICE_UNAVAILABLE", "MODEL_TIMEOUT", "TOOL_CALL_INVALID"])
async def test_other_transient_failures_fall_back_without_a_cooldown(code):
    error = ProviderError("groq", "x", retryable=True, code=code)
    primary, _, llm = _pair([error], ["from fallback"])

    assert (await llm.complete([], None)).content == "from fallback"
    await llm.complete([], None)
    assert primary.calls == 2   # only a 429 says "stop asking for a while"


@pytest.mark.parametrize("code", ["UNAUTHORIZED", "BAD_REQUEST", "MISSING_API_KEY"])
async def test_permanent_failures_are_not_hidden_behind_the_fallback(code):
    # Same key, same request: the fallback would fail identically, and trying it
    # would mask a misconfiguration behind a slower, weaker model.
    _, fallback, llm = _pair([ProviderError("groq", "x", retryable=False, code=code)])

    with pytest.raises(ProviderError) as caught:
        await llm.complete([], None)

    assert caught.value.code == code
    assert fallback.calls == 0


async def test_when_both_are_briefly_limited_it_waits_once_then_answers():
    # Seen live: both models limited, Groq asking for 4-5s. A short pause beats
    # an error on a phone call.
    sleeps = Sleeps()
    _, fallback, llm = _pair([rate_limited(30.0)], [rate_limited(4.0), "after the wait"],
                             sleep=sleeps)

    response = await llm.complete([], None)

    assert response.content == "after the wait"
    assert sleeps.taken == [4.0]
    assert fallback.calls == 2   # the primary is still cooling down, so the fallback again


async def test_after_the_wait_a_recovered_primary_is_preferred():
    sleeps = Sleeps()
    error = ProviderError("groq", "x", retryable=True, code="SERVICE_UNAVAILABLE")
    primary, _, llm = _pair([error, "primary is back"], [rate_limited(3.0)], sleep=sleeps)

    assert (await llm.complete([], None)).content == "primary is back"
    assert primary.calls == 2


async def test_a_long_wait_is_not_sat_through():
    sleeps = Sleeps()
    _, _, llm = _pair([rate_limited()], [rate_limited(MAX_WAIT_SEC + 1)], sleep=sleeps)

    with pytest.raises(ProviderError) as caught:
        await llm.complete([], None)

    assert caught.value.retry_after == MAX_WAIT_SEC + 1
    assert sleeps.taken == []


async def test_it_waits_at_most_once():
    sleeps = Sleeps()
    _, _, llm = _pair([rate_limited()], [rate_limited(2.0), rate_limited(2.0)], sleep=sleeps)

    with pytest.raises(ProviderError):
        await llm.complete([], None)
    assert sleeps.taken == [2.0]


def test_registry_wraps_groq_with_its_fallback(monkeypatch):
    from app.config import settings
    from app.providers import registry as providers

    monkeypatch.setattr(settings, "llm_provider", "groq")
    monkeypatch.setattr(settings, "groq_llm_model", "openai/gpt-oss-120b")
    monkeypatch.setattr(settings, "groq_llm_fallback_model", "openai/gpt-oss-20b")
    providers.get_llm.cache_clear()
    try:
        llm = providers.get_llm()
        assert isinstance(llm, FallbackLLM)
        assert (llm.model, llm.fallback.model) == ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
        assert providers.active()["llm_fallback"] == "groq:openai/gpt-oss-20b"

        monkeypatch.setattr(settings, "groq_llm_fallback_model", "")
        providers.get_llm.cache_clear()
        assert not isinstance(providers.get_llm(), FallbackLLM)
    finally:
        providers.get_llm.cache_clear()


# ---------- A turn that loses its model part-way ----------


class ToolThenFail:
    """Asks for one tool, then fails on the call that would write the reply."""

    name, model = "groq", "openai/gpt-oss-120b"

    def __init__(self, call: ToolCall, error: ProviderError) -> None:
        self.call, self.error, self.calls = call, error, 0

    async def complete(self, messages, tools=None) -> LLMResponse:
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(content=None, tool_calls=[self.call], provider=self.name,
                               model=self.model, duration_ms=1)
        raise self.error


@pytest.fixture
def tools_succeed(monkeypatch):
    """Every tool succeeds without touching the network."""
    ran: list[str] = []

    async def run(name, arguments, *, confirmation=None):
        ran.append(name)
        return ToolResult.success({"pnr": arguments.get("pnr"), "status": "OK"})

    monkeypatch.setattr(registry, "run", run)
    return ran


async def test_a_failure_after_a_change_keeps_the_turn_and_says_what_happened(tools_succeed):
    llm = ToolThenFail(
        ToolCall(id="c1", name="reschedule_booking",
                 arguments={"pnr": "x1y5m7", "flight_number": "QP 1806"}),
        rate_limited(),
    )

    # Returns rather than raises, so the route persists the turn.
    result = await run_turn(
        "the first one please", llm=llm, informed_bookings={"X1Y5M7"},
        flow_state="choosing_flight",
    )

    assert tools_succeed == ["reschedule_booking"]
    assert result.degraded is True
    assert "X1Y5M7 has been moved to flight QP1806" in result.reply
    assert [i.name for i in result.tool_invocations if i.ok] == ["reschedule_booking"]
    # The model is down: asking it again for a reply would only fail again.
    assert llm.calls == 2


async def test_a_failure_after_a_lookup_only_apologises(tools_succeed):
    llm = ToolThenFail(ToolCall(id="c1", name="get_booking", arguments={"pnr": "X1Y5M7"}),
                       rate_limited())

    result = await run_turn("my booking is X1Y5M7", llm=llm)

    # Nothing was changed, so nothing is claimed.
    assert result.degraded is True
    assert result.reply == _FALLBACK_REPLY


async def test_a_failure_before_any_tool_fails_the_turn(tools_succeed):
    # Nothing happened, so "the request failed" is the truth: raise, and let the
    # caller retry.
    llm = StubLLM("openai/gpt-oss-120b", rate_limited())

    with pytest.raises(ProviderError):
        await run_turn("is QP1111 on time?", llm=llm)
    assert tools_succeed == []


async def test_a_turn_records_every_model_that_answered(tools_succeed):
    primary = StubLLM("openai/gpt-oss-120b", rate_limited())
    fallback = StubLLM("openai/gpt-oss-20b", "It is on time.")

    result = await run_turn("is QP1111 on time?", llm=FallbackLLM(primary, fallback))

    assert result.models_used == ["groq:openai/gpt-oss-20b"]
    assert result.reply == "It is on time."
    assert result.degraded is False
