"""
The Groq adapter's failure handling, against a mocked HTTP transport.

No network and no key: what matters is how each answer from Groq is classified,
because the retry engine and the API's status codes act on that classification.
"""

from __future__ import annotations

import json

import httpx
import pytest
from app.providers.base import Message, ProviderError, ToolCall, ToolSpec
from app.providers.llm import groq
from app.providers.llm.groq import GroqLLM

_TOOLS = [ToolSpec(name="get_booking", description="Look up a booking",
                   parameters={"type": "object", "properties": {"pnr": {"type": "string"}}})]
_MESSAGES = [Message(role="user", content="Booking K4TQ2B please")]

_TOOL_USE_FAILED = {
    "error": {
        "message": "Failed to call a function. Please adjust your prompt.",
        "type": "invalid_request_error",
        "code": "tool_use_failed",
    }
}

_OK = {
    "choices": [{
        "message": {
            "content": None,
            "tool_calls": [{
                "id": "call_1",
                "type": "function",
                "function": {"name": "get_booking", "arguments": json.dumps({"pnr": "K4TQ2B"})},
            }],
        }
    }],
    "usage": {"prompt_tokens": 120, "completion_tokens": 18},
}


@pytest.fixture
def replies(monkeypatch):
    """Serve the given responses in order and count the requests made."""
    seen: list[httpx.Request] = []

    def install(*answers: tuple[int, dict | str]) -> list[httpx.Request]:
        queue = list(answers)

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            status, body = queue.pop(0)
            if isinstance(body, str):
                return httpx.Response(status, text=body)
            return httpx.Response(status, json=body)

        monkeypatch.setattr(groq, "_transport", httpx.MockTransport(handler))
        return seen

    return install


def _llm() -> GroqLLM:
    return GroqLLM(api_key="test-key", model="openai/gpt-oss-120b")


async def test_parses_a_tool_call(replies):
    seen = replies((200, _OK))

    response = await _llm().complete(_MESSAGES, _TOOLS)

    assert [c.name for c in response.tool_calls] == ["get_booking"]
    assert response.tool_calls[0].arguments == {"pnr": "K4TQ2B"}
    assert (response.prompt_tokens, response.completion_tokens) == (120, 18)
    assert len(seen) == 1


async def test_invalid_tool_call_is_retried_once(replies):
    # Groq refuses a malformed tool call from the model with a 400. Sampling
    # again usually produces a valid one, so the customer never sees it.
    seen = replies((400, _TOOL_USE_FAILED), (200, _OK))

    response = await _llm().complete(_MESSAGES, _TOOLS)

    assert response.tool_calls[0].name == "get_booking"
    assert len(seen) == 2


async def test_repeated_invalid_tool_call_is_retryable_not_permanent(replies):
    replies((400, _TOOL_USE_FAILED), (400, _TOOL_USE_FAILED))

    with pytest.raises(ProviderError) as caught:
        await _llm().complete(_MESSAGES, _TOOLS)

    # Previously a permanent BAD_REQUEST: the API answered 400 and the turn died.
    assert caught.value.code == "TOOL_CALL_INVALID"
    assert caught.value.retryable is True


async def test_other_400s_stay_permanent_and_are_not_retried(replies):
    seen = replies((400, {"error": {"message": "model not found", "code": "model_not_found"}}))

    with pytest.raises(ProviderError) as caught:
        await _llm().complete(_MESSAGES, _TOOLS)

    assert caught.value.code == "BAD_REQUEST"
    assert caught.value.retryable is False
    assert len(seen) == 1


async def test_a_400_that_is_not_json_is_a_bad_request(replies):
    replies((400, "<html>bad gateway page</html>"))

    with pytest.raises(ProviderError) as caught:
        await _llm().complete(_MESSAGES, _TOOLS)

    assert caught.value.code == "BAD_REQUEST"


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (429, "RATE_LIMITED", True),
        (401, "UNAUTHORIZED", False),
        (403, "UNAUTHORIZED", False),
        (500, "SERVICE_UNAVAILABLE", True),
        (503, "SERVICE_UNAVAILABLE", True),
    ],
)
async def test_status_classification(replies, status, code, retryable):
    replies((status, {"error": {"message": "x"}}))

    with pytest.raises(ProviderError) as caught:
        await _llm().complete(_MESSAGES, _TOOLS)

    assert (caught.value.code, caught.value.retryable) == (code, retryable)


async def test_rate_limit_says_when_to_retry(monkeypatch):
    monkeypatch.setattr(groq, "_transport", httpx.MockTransport(
        lambda request: httpx.Response(429, headers={"retry-after": "48"}, json={})
    ))

    with pytest.raises(ProviderError) as caught:
        await _llm().complete(_MESSAGES, _TOOLS)

    assert caught.value.code == "RATE_LIMITED"
    assert "retry after 48s" in caught.value.message


async def test_missing_key_fails_before_any_request(replies):
    seen = replies()
    llm = _llm()
    llm.api_key = ""

    with pytest.raises(ProviderError) as caught:
        await llm.complete(_MESSAGES, _TOOLS)

    assert (caught.value.code, caught.value.retryable) == ("MISSING_API_KEY", False)
    assert seen == []


_HISTORY = [
    Message(role="system", content="You are an agent."),
    Message(role="user", content="Change booking K4TQ2B"),
    Message(role="assistant", tool_calls=[
        ToolCall(id="c1", name="get_reschedule_options", arguments={"pnr": "K4TQ2B"})
    ]),
    Message(role="tool", content='{"error": "NO_ALTERNATIVES"}', tool_call_id="c1",
            name="get_reschedule_options"),
    Message(role="user", content="Check again please"),
]


def _capture(monkeypatch) -> list[dict]:
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr(groq, "_transport", httpx.MockTransport(handler))
    return sent


async def test_a_request_without_tools_sends_no_tool_structure(monkeypatch):
    # Groq refuses a tool call when no tools were sent, and gpt-oss tries to
    # make one when the history is full of them. Written out as text, it doesn't.
    sent = _capture(monkeypatch)

    await _llm().complete(_HISTORY, None)

    messages = sent[0]["messages"]
    assert "tools" not in sent[0]
    assert all(m["role"] != "tool" and "tool_calls" not in m for m in messages)
    assert '[called get_reschedule_options({"pnr": "K4TQ2B"})]' in messages[2]["content"]
    assert messages[3] == {"role": "system",
                           "content": 'Result of get_reschedule_options: {"error": "NO_ALTERNATIVES"}'}


async def test_a_request_with_tools_keeps_the_structured_history(monkeypatch):
    sent = _capture(monkeypatch)

    await _llm().complete(_HISTORY, _TOOLS)

    messages = sent[0]["messages"]
    assert messages[2]["tool_calls"][0]["function"]["name"] == "get_reschedule_options"
    assert messages[3]["role"] == "tool"
