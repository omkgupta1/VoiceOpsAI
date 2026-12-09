"""
A second model behind the first, for when the free tier says no.

Groq's free tier allows each model 8,000 tokens a minute, counted separately per
model. One turn with history is two or three calls of 1-3k tokens, so a few quick
turns exhaust the minute — measured, on a four-turn test call. Waiting out the
limit is not an option on a phone line, where 48 seconds of silence is a dropped
call. So the same request goes to a second model with its own quota.

The fallback is another hosted model (`openai/gpt-oss-20b`), not the local 7B:
the local model takes ~10s a turn and invents arguments the hosted ones do not.

What falls back, and what does not:

  * Retryable failures (429, 5xx, timeout, network, an invalid tool call) fall
    back: they say nothing about whether the *request* was sound.
  * Permanent ones (bad key, bad request) are raised as they are. The fallback
    shares the key and the request, so it would fail the same way, and quietly
    trying would hide a misconfiguration behind a slower, weaker model.

After a 429 the primary is skipped until its Retry-After has passed. Otherwise
every turn inside that window would pay a wasted round trip to learn the same
thing, and add to the very count it is waiting on.

When both models are limited at once, Groq usually asks for only a few seconds
(measured: 4-5s). A pause that short is better than an error on a phone line, so
it is waited out once — but only up to MAX_WAIT_SEC; anything longer fails the
request, because silence that long is a failure of its own.

The response carries the model that actually answered, so a turn served by the
fallback is visible in the trace, the metrics and the stored transcript.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

from voiceops_telemetry import metrics

from app.providers.base import LLMProvider, LLMResponse, Message, ProviderError, ToolSpec

# Never sit on the fallback longer than this, whatever the provider says: a
# daily-limit 429 can ask for hours, and the primary should be re-tried sooner.
MAX_COOLDOWN_SEC = 120.0
# When a 429 carries no Retry-After. Groq's per-minute window is the usual cause.
DEFAULT_COOLDOWN_SEC = 30.0
# Longest pause to sit through when both models are rate-limited at once.
MAX_WAIT_SEC = 5.0


class FallbackLLM:
    def __init__(
        self,
        primary: LLMProvider,
        fallback: LLMProvider,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        # Reported as the primary: it is what is configured, and what answers
        # whenever the free tier allows.
        self.name = primary.name
        self.model = primary.model
        self._clock = clock
        self._sleep = sleep
        self._cooldown_until = 0.0

    @property
    def cooling_down(self) -> bool:
        return self._clock() < self._cooldown_until

    async def complete(
        self, messages: list[Message], tools: list[ToolSpec] | None = None
    ) -> LLMResponse:
        if self.cooling_down:
            reason = "COOLDOWN"
        else:
            try:
                return await self.primary.complete(messages, tools)
            except ProviderError as exc:
                if not exc.retryable:
                    raise
                reason = exc.code
                if exc.code == "RATE_LIMITED":
                    wait = exc.retry_after if exc.retry_after is not None else DEFAULT_COOLDOWN_SEC
                    self._cooldown_until = self._clock() + min(wait, MAX_COOLDOWN_SEC)

        metrics.llm_fallback_total.labels(self.primary.model, self.fallback.model, reason).inc()
        try:
            return await self.fallback.complete(messages, tools)
        except ProviderError as exc:
            wait = exc.retry_after
            if exc.code != "RATE_LIMITED" or wait is None or wait > MAX_WAIT_SEC:
                raise
        # Both limited, and only briefly. Wait once, then ask whichever model
        # should be free by now; if that fails too, its error stands.
        await self._sleep(wait)
        model = self.fallback if self.cooling_down else self.primary
        return await model.complete(messages, tools)
