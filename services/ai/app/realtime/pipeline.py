"""
One real-time call, as a Pipecat pipeline.

The same pipeline serves every transport; only the transport (and the audio
rates a phone line forces) differ:

  * browser: WebRTC (`SmallWebRTCTransport`), peer to peer with the dashboard.
    WebRTC rather than a WebSocket because the browser's echo cancellation
    works on WebRTC audio: without it the agent hears itself through the
    caller's speakers and "interrupts" its own replies.
  * phone: Twilio Media Streams over a WebSocket, 8kHz μ-law (`phone.py`).
    Echo is the phone's problem there, and it handles it.
"""

from __future__ import annotations

import asyncio

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner
from voiceops_telemetry import metrics

from app.config import settings
from app.core import caller as callers
from app.core import focus, persistence
from app.providers.registry import get_stt, get_tts
from app.realtime.brain import PlaybackTracker, VoiceOpsBrain
from app.realtime.services import ProviderSTT, ProviderTTS


async def run_call(
    transport: BaseTransport,
    *,
    channel: str,
    audio_in_sample_rate: int | None = None,
    audio_out_sample_rate: int | None = None,
    call_id: str | None = None,
    caller: callers.Caller = callers.SYSTEM,
    focus_pnr: str | None = None,
    greeting: str | None = None,
    max_call_sec: int | None = None,
) -> str:
    """
    Run one call until the caller hangs up. Returns the call id.

    `call_id` is given when the call row already exists: a phone call is
    created when we dial, before anyone answers (and its `greeting` was worked
    out then). `focus_pnr` starts the call about one of the caller's bookings.
    """
    call_id = call_id or await persistence.create_call(
        channel=channel, customer_id=caller.customer, started_by=caller.user,
    )
    if greeting is None and focus_pnr:
        greeting = await focus.start(call_id, caller.customer, focus_pnr, spoken=True)
    metrics.realtime_events_total.labels(channel, "connected").inc()
    logger.info(f"call {call_id}: {channel} connected")

    stt = ProviderSTT(get_stt())
    tts = ProviderTTS(get_tts())

    # Pipecat's own record of the conversation. Only used for turn-taking and to
    # hand the brain what the caller said; the history the model sees comes
    # from Postgres, like every other channel's.
    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )
    brain = VoiceOpsBrain(call_id, channel=channel, caller=caller, greeting=greeting)
    tracker = PlaybackTracker(brain)

    pipeline = Pipeline([
        transport.input(),
        stt,
        user_aggregator,
        brain,
        tts,
        transport.output(),
        tracker,
        assistant_aggregator,
    ])

    rates = {
        key: value for key, value in (
            ("audio_in_sample_rate", audio_in_sample_rate),
            ("audio_out_sample_rate", audio_out_sample_rate),
        ) if value
    }
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, **rates),
        # A call nobody speaks on for this long is over (a tab left open).
        idle_timeout_secs=300,
    )
    runner = WorkerRunner(handle_sigint=False)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        await brain.greet()

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await runner.cancel()

    # A hard ceiling on top of the idle timeout: a call that keeps talking
    # still ends. Phone calls have their own (Twilio's) and pass it through.
    async def _hang_up_at_limit() -> None:
        await asyncio.sleep(max_call_sec or settings.realtime_max_call_sec)
        logger.info(f"call {call_id}: reached the time limit, hanging up")
        metrics.realtime_events_total.labels(channel, "time_limit").inc()
        await runner.cancel()

    limit = asyncio.create_task(_hang_up_at_limit())
    try:
        await runner.add_workers(worker)
        await runner.run()
    finally:
        limit.cancel()
        await persistence.end_call(call_id=call_id)
        metrics.realtime_events_total.labels(channel, "disconnected").inc()
        logger.info(f"call {call_id}: {channel} ended")
    return call_id
