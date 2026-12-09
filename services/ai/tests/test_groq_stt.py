"""
The Groq speech-to-text adapter, against a mocked HTTP transport.

What is sent matters as much as how answers are classified: the model, the
vocabulary prompt and temperature 0 were each chosen by measurement, and a
refactor that quietly dropped one would only show up as worse hearing.
"""

from __future__ import annotations

import httpx
import pytest
from app.providers.base import ProviderError
from app.providers.stt import groq
from app.providers.stt.groq import GroqSTT


@pytest.fixture
def groq_answers(monkeypatch):
    """Answer every request with one response; keep the requests."""
    seen: list[httpx.Request] = []

    def install(status: int, body: dict | None = None, headers: dict | None = None):
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(status, json=body or {}, headers=headers)

        monkeypatch.setattr(groq, "_transport", httpx.MockTransport(handler))
        return seen

    return install


def _stt(**kwargs) -> GroqSTT:
    return GroqSTT(api_key="test-key", model="whisper-large-v3", **kwargs)


async def test_returns_the_transcript(groq_answers):
    groq_answers(200, {"text": "  Is flight 6E762 delayed?  "})

    transcript = await _stt().transcribe(b"RIFF...", mime_type="audio/wav")

    assert transcript.text == "Is flight 6E762 delayed?"
    assert (transcript.provider, transcript.language) == ("groq", "en")


async def test_sends_the_measured_settings(groq_answers):
    seen = groq_answers(200, {"text": "ok"})

    await _stt(prompt="Flight numbers like 6E762.").transcribe(b"x", mime_type="audio/webm")

    body = seen[0].content.decode(errors="replace")
    for field, value in (("model", "whisper-large-v3"), ("temperature", "0"),
                         ("language", "en"), ("prompt", "Flight numbers like 6E762.")):
        assert f'name="{field}"\r\n\r\n{value}' in body, field
    # The browser records webm; the filename extension is how Groq knows.
    assert 'filename="audio.webm"' in body


async def test_an_empty_prompt_is_not_sent(groq_answers):
    seen = groq_answers(200, {"text": "ok"})

    await _stt(prompt="").transcribe(b"x")

    assert 'name="prompt"' not in seen[0].content.decode(errors="replace")


async def test_rate_limit_is_retryable_and_says_when(groq_answers):
    groq_answers(429, headers={"retry-after": "7"})

    with pytest.raises(ProviderError) as caught:
        await _stt().transcribe(b"x")

    assert (caught.value.code, caught.value.retryable, caught.value.retry_after) == (
        "RATE_LIMITED", True, 7.0)


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "UNAUTHORIZED", False),
        (400, "TRANSCRIPTION_FAILED", False),
        (413, "TRANSCRIPTION_FAILED", False),
        (500, "SERVICE_UNAVAILABLE", True),
    ],
)
async def test_status_classification(groq_answers, status, code, retryable):
    groq_answers(status, {"error": {"message": "x"}})

    with pytest.raises(ProviderError) as caught:
        await _stt().transcribe(b"x")

    assert (caught.value.code, caught.value.retryable) == (code, retryable)


async def test_empty_audio_is_refused_before_any_request(groq_answers):
    seen = groq_answers(200, {"text": "never"})

    with pytest.raises(ProviderError) as caught:
        await _stt().transcribe(b"")

    assert caught.value.code == "EMPTY_AUDIO"
    assert seen == []
