"""HTTP surface for the AI service."""

from __future__ import annotations

import base64

import voiceops_telemetry as telemetry
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from voiceops_telemetry import metrics

from app.core import caller as callers
from app.core import focus, persistence
from app.orchestrator.session import persist as _persist
from app.orchestrator.session import stamp_models as _stamp_models
from app.orchestrator.session import to_messages as _to_messages
from app.orchestrator.turn import run_turn
from app.providers.base import ProviderError
from app.providers.registry import active, get_llm, get_stt, get_tts
from app.tools.base import registry

router = APIRouter(prefix="/v1", tags=["voice"])


class TurnRequest(BaseModel):
    message: str = Field(min_length=1, description="What the customer said")
    # Omit on the first turn; the response carries the id to use for the rest.
    call_id: str | None = None
    channel: str = "browser"
    # Set when the customer started from a trip's "Talk to the agent": a new
    # call opens about that booking (see app/core/focus.py). Ignored after.
    focus_pnr: str | None = Field(None, max_length=12)


class TurnResponse(BaseModel):
    call_id: str
    reply: str
    intent: str | None
    escalated: bool
    tool_calls: list[dict]
    timings: dict
    providers: dict
    truncated: bool
    # True when the agent asked the customer to confirm a change rather than
    # making it. The Phase 8 dashboard surfaces this as a distinct call state.
    awaiting_confirmation: bool
    flow: dict
    # Operations handed to the queue because they failed transiently mid-call.
    queued_jobs: list[dict]


# Said back when the microphone produced no words. Short on purpose: it is
# spoken aloud, and the customer is being asked to simply repeat themselves.
_NOTHING_HEARD = "Sorry, I didn't catch that. Could you say it again?"


@router.post("/turn", response_model=TurnResponse)
async def turn(
    request: TurnRequest, caller: callers.Caller = Depends(callers.from_headers),
) -> TurnResponse:
    callers.use(caller)
    call_id, is_new = await callers.open_call(caller, request.call_id, request.channel)
    # A call started from a booking already has a turn: the agent's question.
    focused = is_new and bool(await focus.start(call_id, caller.customer, request.focus_pnr))
    brief = await focus.brief_for(caller.customer, call_id)

    history = (_to_messages(await persistence.load_history(call_id))
               if request.call_id or focused else [])
    informed = await persistence.get_informed_bookings(call_id) if request.call_id else set()
    flow_id, flow_state = (
        await persistence.get_flow_position(call_id) if request.call_id else (None, None)
    )

    try:
        result = await run_turn(
            request.message, llm=get_llm(), history=history, informed_bookings=informed,
            flow_id=flow_id, flow_state=flow_state, call_id=call_id, brief=brief,
        )
    except ProviderError as exc:
        # Surfaced with its retryable flag intact so the caller — and later the
        # retry engine — can tell a transient failure from a misconfiguration.
        raise HTTPException(
            status_code=503 if exc.retryable else 400,
            detail={"code": exc.code, "message": exc.message, "retryable": exc.retryable},
        ) from exc

    providers = _stamp_models(active(), result)
    await _persist(call_id=call_id, user_message=request.message, result=result,
                   providers=providers)

    return TurnResponse(
        call_id=call_id,
        reply=result.reply,
        intent=result.intent,
        escalated=result.escalated,
        tool_calls=[i.as_dict() for i in result.tool_invocations],
        timings={
            "llm_ms": result.llm_ms,
            "tools_ms": result.tools_ms,
            "total_ms": result.total_ms,
            "iterations": result.iterations,
        },
        providers=providers,
        truncated=result.truncated,
        awaiting_confirmation=result.awaiting_confirmation,
        flow={"id": result.flow_id, "state": result.flow_state},
        queued_jobs=result.queued_jobs,
    )


@router.get("/focus/{pnr}")
async def focus_preview(
    pnr: str, caller: callers.Caller = Depends(callers.from_headers),
) -> dict:
    """
    What the agent will open with if a chat starts from this booking, so the
    customer sees the question before typing. Creates nothing.
    """
    trip = await focus.lookup(caller.customer, pnr) if caller.customer else None
    if trip is None:
        # Not theirs, or not a booking: the same answer either way.
        raise HTTPException(404, {"code": "BOOKING_NOT_FOUND", "retryable": False,
                                  "message": "No such booking on your account"})
    first = await focus.first_name(caller.customer)
    return {
        "pnr": trip["pnr"],
        "opener": focus.opener(trip, first_name=first),
        "flight_number": trip["flight_number"],
        "airline": trip["airline"],
        "origin": trip["origin"],
        "destination": trip["destination"],
        "origin_city": trip["origin_city"],
        "destination_city": trip["destination_city"],
        "departs": trip["departs"],
        "status": trip["status"],
    }


@router.post("/calls/{call_id}/end")
async def end_call(call_id: str) -> dict:
    await persistence.end_call(call_id=call_id)
    return {"call_id": call_id, "status": "ended"}


@router.get("/tools")
async def list_tools() -> dict:
    """What the model is offered. Useful when a tool is not being called as expected."""
    return {
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                "mutating": tool.mutating,
            }
            for tool in registry.tools.values()
        ]
    }


class AudioTurnResponse(BaseModel):
    call_id: str
    # What we heard. Surfaced separately from the reply because a wrong answer is
    # usually a misheard question, and without this you cannot tell the two apart.
    transcript: str
    reply: str
    intent: str | None
    escalated: bool
    tool_calls: list[dict]
    timings: dict
    providers: dict
    truncated: bool
    awaiting_confirmation: bool
    flow: dict
    queued_jobs: list[dict]
    audio: dict | None


@router.post("/turn/audio", response_model=AudioTurnResponse)
async def audio_turn(
    audio: UploadFile = File(..., description="Recorded speech (WebM/Opus, WAV, MP4…)"),
    call_id: str | None = Form(None),
    channel: str = Form("browser"),
    caller: callers.Caller = Depends(callers.from_headers),
) -> AudioTurnResponse:
    """
    One spoken exchange: speech in, speech out.

    Audio comes back as base64 in the JSON rather than as a binary body, so a
    single round trip carries the reply, what we heard, and what the agent did.
    Phase 12 will move the audio to S3 and return a URL; at conversational
    lengths (tens of kilobytes) inlining it is not worth a second request.
    """
    raw = await audio.read()
    callers.use(caller)
    resolved_call_id, _ = await callers.open_call(caller, call_id, channel)
    providers = active()

    # ---- Speech to text ----
    try:
        with telemetry.span(
            "stt.transcribe",
            attributes={
                "stt.provider": providers.get("stt"),
                "stt.bytes": len(raw),
                "stt.mime_type": audio.content_type or "audio/wav",
                "call.id": resolved_call_id,
            },
        ) as stt_span:
            transcript = await get_stt().transcribe(
                raw, mime_type=audio.content_type or "audio/wav"
            )
            stt_span.set_attribute("stt.duration_ms", transcript.duration_ms)
            # The transcript itself, because the single most common failure in
            # this pipeline is the model acting correctly on a misheard flight
            # number. Without it the trace shows a confident answer to a
            # question nobody asked.
            stt_span.set_attribute("stt.text", transcript.text or "")
        metrics.voice_stage_seconds.labels("stt", providers.get("stt", "unknown")).observe(
            transcript.duration_ms / 1000
        )
    except ProviderError as exc:
        raise HTTPException(
            status_code=503 if exc.retryable else 400,
            detail={"code": exc.code, "message": exc.message, "retryable": exc.retryable},
        ) from exc

    # Silence, or a mis-click. Answered directly: running an empty string through
    # the model would produce a confident reply to nothing at all.
    if not transcript.text:
        return AudioTurnResponse(
            call_id=resolved_call_id, transcript="", reply=_NOTHING_HEARD,
            intent=None, escalated=False, tool_calls=[],
            timings={"stt_ms": transcript.duration_ms, "llm_ms": 0, "tts_ms": 0,
                     "tools_ms": 0, "total_ms": transcript.duration_ms},
            providers=providers, truncated=False, awaiting_confirmation=False,
            flow={"id": "", "state": ""}, queued_jobs=[],
            audio=await _speak(_NOTHING_HEARD),
        )

    # ---- Reasoning and tools ----
    history = _to_messages(await persistence.load_history(resolved_call_id)) if call_id else []
    informed = await persistence.get_informed_bookings(resolved_call_id) if call_id else set()
    flow_id, flow_state = (
        await persistence.get_flow_position(resolved_call_id) if call_id else (None, None)
    )

    try:
        result = await run_turn(
            transcript.text, llm=get_llm(), history=history, informed_bookings=informed,
            flow_id=flow_id, flow_state=flow_state, call_id=resolved_call_id,
            brief=await focus.brief_for(caller.customer, resolved_call_id),
        )
    except ProviderError as exc:
        raise HTTPException(
            status_code=503 if exc.retryable else 400,
            detail={"code": exc.code, "message": exc.message, "retryable": exc.retryable},
        ) from exc
    providers = _stamp_models(providers, result)

    # ---- Text to speech ----
    # A synthesis failure must not lose the answer: the text is already correct
    # and the caller can still show it, so this degrades to a silent reply.
    spoken = await _speak(result.reply)

    await _persist(
        call_id=resolved_call_id, user_message=transcript.text, result=result,
        providers=providers, stt_ms=transcript.duration_ms,
        tts_ms=spoken["synthesis_ms"] if spoken else None,
        confidence=transcript.confidence,
    )

    return AudioTurnResponse(
        call_id=resolved_call_id,
        transcript=transcript.text,
        reply=result.reply,
        intent=result.intent,
        escalated=result.escalated,
        tool_calls=[i.as_dict() for i in result.tool_invocations],
        timings={
            "stt_ms": transcript.duration_ms,
            "llm_ms": result.llm_ms,
            "tts_ms": spoken["synthesis_ms"] if spoken else 0,
            "tools_ms": result.tools_ms,
            "total_ms": transcript.duration_ms + result.total_ms
                        + (spoken["synthesis_ms"] if spoken else 0),
        },
        providers=providers,
        truncated=result.truncated,
        awaiting_confirmation=result.awaiting_confirmation,
        flow={"id": result.flow_id, "state": result.flow_state},
        queued_jobs=result.queued_jobs,
        audio=spoken,
    )


async def _speak(text: str) -> dict | None:
    """Synthesise a reply, returning None rather than raising if TTS is unavailable."""
    try:
        with telemetry.span(
            "tts.synthesize", attributes={"tts.characters": len(text)}
        ) as tts_span:
            rendered = await get_tts().synthesize(text)
            tts_span.set_attribute("tts.duration_ms", rendered.duration_ms)
            tts_span.set_attribute("tts.audio_ms", rendered.audio_ms)
        metrics.voice_stage_seconds.labels("tts", "piper").observe(rendered.duration_ms / 1000)
    except ProviderError:
        return None
    return {
        "mime_type": rendered.mime_type,
        "base64": base64.b64encode(rendered.data).decode(),
        "audio_ms": rendered.audio_ms,
        "synthesis_ms": rendered.duration_ms,
        "sample_rate": rendered.sample_rate,
    }
