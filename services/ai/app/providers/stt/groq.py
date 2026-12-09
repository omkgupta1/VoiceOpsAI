"""
Groq Whisper — hosted speech-to-text on a free tier. The default since Dec 2026.

A cloud server has no Apple GPU for whisper.cpp, so speech goes to Groq. Its
limits are counted in audio seconds, separately from the LLM's tokens (free
tier: 20 requests/min, 2,000/day, 7,200 audio seconds/hour).

Model and prompt were chosen by measurement, on identifiers — the values a
misheard word turns into a failed lookup. Twelve phrases spoken by Piper, three
runs each on the same audio:

    whisper-large-v3, no prompt      18/36 identifiers intact
    whisper-large-v3 + prompt        27/36   <- this
    whisper-large-v3-turbo + prompt  21/36   (faster, but hears K4TQ2B as K40Q2B)

Without the prompt, "6E6814" came back as "66,814". The prompt's examples are
deliberately not real bookings: it teaches the *shape* of an identifier, and
must never make Whisper prefer one particular reference.

Unlike the local provider this needs no ffmpeg step — Groq accepts the common
container formats directly.
"""

from __future__ import annotations

import time

import httpx

from app.config import settings
from app.providers.base import ProviderError, Transcript, retry_after_seconds

API_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

# Replaced in tests with an httpx.MockTransport; None means the real network.
_transport: httpx.AsyncBaseTransport | None = None

_EXTENSIONS = {
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/webm": "webm",
    "audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/flac": "flac",
}


class GroqSTT:
    name = "groq"

    def __init__(
        self, api_key: str | None = None, model: str | None = None, prompt: str | None = None
    ) -> None:
        self.api_key = api_key or settings.groq_api_key
        self.model = model or settings.groq_stt_model
        self.prompt = settings.groq_stt_prompt if prompt is None else prompt

    def _form(self) -> dict[str, str]:
        # Temperature 0: the same audio should give the same transcript, so a
        # mishearing is reproducible rather than a coin toss.
        form = {"model": self.model, "response_format": "json", "language": "en",
                "temperature": "0"}
        if self.prompt:
            form["prompt"] = self.prompt
        return form

    async def transcribe(self, audio: bytes, *, mime_type: str = "audio/wav") -> Transcript:
        if not audio:
            raise ProviderError(self.name, "No audio supplied", retryable=False, code="EMPTY_AUDIO")
        if not self.api_key:
            raise ProviderError(
                self.name,
                "GROQ_API_KEY is not set — get a free key at https://console.groq.com/keys",
                retryable=False, code="MISSING_API_KEY",
            )

        filename = f"audio.{_EXTENSIONS.get(mime_type, 'wav')}"
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=60.0, transport=_transport) as client:
                response = await client.post(
                    API_URL,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    files={"file": (filename, audio, mime_type)},
                    data=self._form(),
                )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                self.name, "Timed out", retryable=True, code="STT_TIMEOUT", cause=exc
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                self.name, f"Network error: {exc}", retryable=True,
                code="CONNECTION_FAILED", cause=exc,
            ) from exc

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
                self.name, f"Groq rejected the audio: {response.text[:200]}",
                retryable=False, code="TRANSCRIPTION_FAILED",
            )

        return Transcript(
            text=(response.json().get("text") or "").strip(),
            provider=self.name,
            duration_ms=int((time.perf_counter() - started) * 1000),
            language="en",
        )
