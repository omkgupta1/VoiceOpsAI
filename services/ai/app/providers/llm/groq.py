"""
Groq — hosted LLM on a free tier, OpenAI-compatible API.

Verified end to end with `openai/gpt-oss-120b` (about 1s a turn, against ~10s
for the local 7B). The free tier allows 8,000 tokens a minute and 1,000
requests a day on that model, so 429 is an expected answer, not an exception.

One Groq-specific failure: Groq validates the model's tool call against the
tool's schema on its side, and when the model writes a bad one (a missing
required argument, malformed JSON) it answers 400 `tool_use_failed` instead of
returning the call. That is a sampling accident, not a bad request from us, so
it is retried once and then surfaced as retryable `TOOL_CALL_INVALID` — never
as a permanent BAD_REQUEST that would end the customer's turn.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.config import settings
from app.providers.base import (
    LLMResponse,
    Message,
    ProviderError,
    ToolCall,
    ToolSpec,
    retry_after_seconds,
)

API_URL = "https://api.groq.com/openai/v1/chat/completions"

# Replaced in tests with an httpx.MockTransport; None means the real network.
_transport: httpx.AsyncBaseTransport | None = None

# Extra attempts when Groq rejects the model's own tool call as invalid.
TOOL_CALL_RETRIES = 1




def _is_tool_use_failure(response: httpx.Response) -> bool:
    if response.status_code != 400:
        return False
    try:
        error = response.json().get("error", {})
    except ValueError:
        return False
    return isinstance(error, dict) and error.get("code") == "tool_use_failed"


def _to_wire(message: Message) -> dict[str, Any]:
    if message.role == "tool":
        return {
            "role": "tool",
            "tool_call_id": message.tool_call_id,
            "content": message.content or "",
        }

    payload: dict[str, Any] = {"role": message.role, "content": message.content or ""}
    if message.tool_calls:
        payload["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                # The OpenAI shape carries arguments as a JSON *string*.
                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
            }
            for c in message.tool_calls
        ]
    return payload


def _to_plain_wire(messages: list[Message]) -> list[dict[str, Any]]:
    """
    The conversation with its tool round trips written out as text.

    Used only when a request offers no tools. The orchestrator does that on
    purpose (the last pass of a turn, the final re-ask, the escalated state), but
    gpt-oss on Groq reads a history full of tool calls and tries to make another
    one, which Groq refuses with 400 `tool_use_failed`, because no tools were
    sent. Measured on one such history: 2 of 3 requests failed on gpt-oss-120b,
    and `tool_choice: "none"` with the tools listed was worse (3 of 3). With the
    round trips flattened to text: 10 of 10 succeeded across both models.
    """
    wire: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "tool":
            wire.append({
                "role": "system",
                "content": f"Result of {message.name or 'a tool'}: {message.content or ''}",
            })
        elif message.tool_calls:
            calls = "; ".join(f"{c.name}({json.dumps(c.arguments)})" for c in message.tool_calls)
            text = f"{message.content or ''} [called {calls}]".strip()
            wire.append({"role": "assistant", "content": text})
        else:
            wire.append(_to_wire(message))
    return wire


class GroqLLM:
    name = "groq"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self.api_key = api_key or settings.groq_api_key
        self.model = model or settings.groq_llm_model

    async def complete(
        self, messages: list[Message], tools: list[ToolSpec] | None = None
    ) -> LLMResponse:
        if not self.api_key:
            raise ProviderError(
                self.name,
                "GROQ_API_KEY is not set — get a free key at https://console.groq.com/keys",
                retryable=False, code="MISSING_API_KEY",
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": (
                [_to_wire(m) for m in messages] if tools else _to_plain_wire(messages)
            ),
            "temperature": 0.3,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
            payload["tool_choice"] = "auto"

        started = time.perf_counter()
        for attempt in range(TOOL_CALL_RETRIES + 1):
            response = await self._post(payload)
            if not _is_tool_use_failure(response):
                break
            if attempt == TOOL_CALL_RETRIES:
                raise ProviderError(
                    self.name,
                    f"The model produced an invalid tool call {TOOL_CALL_RETRIES + 1} times",
                    retryable=True, code="TOOL_CALL_INVALID",
                )

        # Free tiers rate-limit aggressively, so 429 is the expected failure
        # here rather than an exceptional one.
        # The binding limit on the free tier is tokens per minute (8,000), not
        # requests per day: one turn with history is 2-3 calls of ~1-3k tokens,
        # so a few quick turns exhaust the minute. Say how long until it resets.
        if response.status_code == 429:
            wait = retry_after_seconds(response.headers.get("retry-after"))
            raise ProviderError(
                self.name,
                f"Rate limited by Groq on {self.model}"
                + (f" (retry after {wait:g}s)" if wait is not None else ""),
                retryable=True, code="RATE_LIMITED", retry_after=wait,
            )
        if response.status_code in (401, 403):
            raise ProviderError(
                self.name, "Groq rejected the API key", retryable=False, code="UNAUTHORIZED"
            )
        if response.status_code >= 500:
            raise ProviderError(
                self.name, f"Groq returned {response.status_code}",
                retryable=True, code="SERVICE_UNAVAILABLE",
            )
        if response.status_code >= 400:
            raise ProviderError(
                self.name, f"Groq rejected the request: {response.text[:200]}",
                retryable=False, code="BAD_REQUEST",
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        body = response.json()
        choice = body["choices"][0]["message"]

        tool_calls: list[ToolCall] = []
        for entry in choice.get("tool_calls") or []:
            function = entry.get("function", {})
            raw_args = function.get("arguments") or "{}"
            try:
                arguments = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                arguments = {}
            tool_calls.append(
                ToolCall(id=entry.get("id", ""), name=function.get("name", ""), arguments=arguments)
            )

        usage = body.get("usage", {})
        return LLMResponse(
            content=choice.get("content") or None,
            tool_calls=tool_calls,
            provider=self.name,
            model=self.model,
            duration_ms=elapsed_ms,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )

    async def _post(self, payload: dict[str, Any]) -> httpx.Response:
        try:
            async with httpx.AsyncClient(
                timeout=settings.llm_timeout_sec, transport=_transport
            ) as client:
                return await client.post(
                    API_URL,
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                self.name, f"Timed out after {settings.llm_timeout_sec}s",
                retryable=True, code="MODEL_TIMEOUT", cause=exc,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                self.name, f"Network error: {exc}", retryable=True,
                code="CONNECTION_FAILED", cause=exc,
            ) from exc
