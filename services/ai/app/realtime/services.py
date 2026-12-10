"""
Our speech providers, as Pipecat services.

Pipecat ships its own Groq STT and Piper TTS, but using them would give the app
two speech stacks: the push-to-talk route on `providers/`, real-time calls on
Pipecat's copies, each with its own settings, quirks and fixes. These adapters
put the existing providers behind Pipecat's interfaces instead, so
`STT_PROVIDER` / `TTS_PROVIDER` choose for both, and the measured Groq setup
(whisper-large-v3 with the vocabulary prompt, temperature 0) carries over as is.

Pipecat's own Piper also runs the model in-process via the GPL-licensed
`piper-tts` package; ours runs the `piper` binary as a subprocess.
"""

from __future__ import annotations

import io
import wave
from collections.abc import AsyncGenerator

from loguru import logger
from pipecat.frames.frames import ErrorFrame, Frame, TranscriptionFrame, TTSAudioRawFrame
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.utils.time import time_now_iso8601

from app.providers.base import ProviderError, STTProvider, TTSProvider


class ProviderSTT(SegmentedSTTService):
    """
    Transcribes each utterance the VAD cuts out, with our STT provider.

    Segmented rather than streaming because Groq's Whisper is a batch API: it
    takes a finished clip. The VAD decides where a clip ends; Pipecat hands it
    over as WAV, which is what the provider already accepts.
    """

    def __init__(self, provider: STTProvider, **kwargs) -> None:
        # Settings are Pipecat's runtime-tunable knobs; ours are fixed by .env,
        # so they are declared for completeness, not used.
        super().__init__(
            settings=STTSettings(model=getattr(provider, "model", None), language="en"),
            # Groq's batch Whisper answers in ~450ms (measured); Pipecat uses
            # this to judge how long to wait for a transcript after speech ends.
            ttfs_p99_latency=1.5,
            **kwargs,
        )
        self._provider = provider

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        try:
            transcript = await self._provider.transcribe(audio, mime_type="audio/wav")
        except ProviderError as exc:
            # Pipecat keeps the call alive on an ErrorFrame (non-fatal); the
            # caller just isn't heard this once, as on a bad phone line.
            logger.warning(f"STT failed: {exc.code} {exc.message}")
            yield ErrorFrame(error=f"STT failed: {exc.code}")
            return
        text = (transcript.text or "").strip()
        if text:
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601())


def wav_to_pcm(data: bytes) -> tuple[bytes, int, int]:
    """(16-bit PCM frames, sample rate, channels) from a WAV file's bytes."""
    with wave.open(io.BytesIO(data), "rb") as handle:
        if handle.getsampwidth() != 2:
            raise ValueError(f"expected 16-bit audio, got {8 * handle.getsampwidth()}-bit")
        return handle.readframes(handle.getnframes()), handle.getframerate(), handle.getnchannels()


class ProviderTTS(TTSService):
    """
    Speaks each sentence with our TTS provider.

    Pipecat's TTSService splits the reply into sentences and calls this once per
    sentence, so the first sentence plays while the next is still being
    synthesised. Audio leaves at the provider's own rate (Piper: 22.05kHz);
    the base class resamples it for the transport (16kHz for the browser, 8kHz
    for a phone line).
    """

    # Pipecat's playback chunk: 20ms frames keep interruption responsive.
    _CHUNK_MS = 20

    def __init__(self, provider: TTSProvider, **kwargs) -> None:
        super().__init__(
            settings=TTSSettings(model=None, voice=getattr(provider, "name", None),
                                 language="en"),
            **kwargs,
        )
        self._provider = provider

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        try:
            await self.start_ttfb_metrics()
            audio = await self._provider.synthesize(text)
            await self.stop_ttfb_metrics()
            pcm, rate, channels = wav_to_pcm(audio.data)
        except (ProviderError, ValueError) as exc:
            logger.warning(f"TTS failed: {exc}")
            yield ErrorFrame(error=f"TTS failed: {exc}")
            return

        step = int(rate * self._CHUNK_MS / 1000) * 2 * channels
        for start in range(0, len(pcm), step):
            yield TTSAudioRawFrame(
                audio=pcm[start:start + step], sample_rate=rate, num_channels=channels,
                context_id=context_id,
            )
