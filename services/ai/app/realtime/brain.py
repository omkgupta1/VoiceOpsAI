"""
The agent's reasoning inside a real-time call.

Pipecat runs the call: audio in, voice activity detection, turn-taking,
interruptions, audio out. Where a Pipecat app would put its LLM service, this
processor sits instead and runs the same orchestrator as every other channel
(`run_turn`: flows, MCP tools, the confirmation gate) through the same
load/persist path (`orchestrator/session.py`). So a real-time call is, to the
rest of the system, a call with a lot of quick turns.

    transport in → STT → user aggregator (VAD, turn end) → VoiceOpsBrain → TTS
        → transport out → PlaybackTracker

Three things a hold-to-talk turn never had to deal with:

**The caller can talk over the agent.** The confirmation gate lets a booking be
changed only after its details were read back on an earlier turn. A readback
the caller interrupted was generated, but not heard, so it must not count:
if the reply carrying a readback does not finish playing, the bookings it
made confirmable are taken back. "Finished playing" is observed after the
output transport (`PlaybackTracker`), which releases a reply's end marker only
once the audio before it has been written out at real-time pace.

**The caller can say more while the agent is thinking.** Turns run one at a
time. When a turn finishes after the caller has already started another, its
answer is stale and is dropped unheard — not persisted, so the transcript,
flow position and gate state are as if it never ran — and the caller's words
are answered together on the next turn. Unless it *changed* something: a
cancellation that happened must be said, and recorded, whatever came after.

**A turn must not be cut off halfway.** Pipecat cancels a processor's work on
an interruption. A turn that had already cancelled a booking and was then
cancelled before persisting would lose the record of it (the bug §19 #25d was
about). So each turn runs as its own task, outside the interruption's reach.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import voiceops_telemetry as telemetry
from loguru import logger
from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TTSSpeakFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from voiceops_telemetry import metrics

from app.core import caller as callers
from app.core import focus, persistence
from app.orchestrator.session import load_state, persist, stamp_models
from app.orchestrator.turn import TurnResult, run_turn
from app.providers.base import ProviderError
from app.providers.registry import active, get_llm
from app.tools.base import registry

GREETING = "Hello, you're through to airline support. How can I help you today?"
# Said when the model is unavailable. The call stays up: the caller can try again.
TROUBLE = "Sorry, I'm having trouble right now. Could you say that again in a moment?"


@dataclass(slots=True)
class _Reply:
    """A reply on its way to the caller's ear."""

    end_frame_id: int
    # Bookings this reply's turn made confirmable. Revoked if it isn't heard.
    newly_informed: set[str] = field(default_factory=set)


def user_texts(context) -> list[str]:
    """Every user message in a Pipecat context, as plain text, in order."""
    texts: list[str] = []
    for message in context.get_messages():
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = " ".join(
                part.get("text", "") for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        texts.append(str(content or "").strip())
    return texts


def changed_something(result: TurnResult) -> bool:
    """Did this turn change a booking, or hand a change to the queue?"""
    if result.queued_jobs:
        return True
    for invocation in result.tool_invocations:
        tool = registry.get(invocation.name)
        if invocation.ok and tool is not None and tool.mutating:
            return True
    return False


class VoiceOpsBrain(FrameProcessor):
    def __init__(self, call_id: str, *, channel: str,
                 caller: callers.Caller = callers.SYSTEM, greeting: str | None = None,
                 **kwargs) -> None:
        super().__init__(**kwargs)
        self.call_id = call_id
        # A call started from a booking opens by asking about it (app/core/focus.py).
        self.greeting = greeting or GREETING
        self.channel = channel
        # Whose call it is. Set again in every turn's task: turns run in tasks
        # Pipecat started, which don't inherit the HTTP request's context.
        self.caller = caller
        self._lock = asyncio.Lock()
        # How many of the context's user messages have been answered.
        self._answered = 0
        # Bumped for every user turn the aggregator hands over; a turn whose
        # number is no longer the latest when it finishes is stale.
        self._latest_turn = 0
        self._speaking: _Reply | None = None

    # ---------- Frames ----------

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if isinstance(frame, LLMContextFrame):
            # Consumed here: nothing downstream is an LLM.
            if not frame.speculation:
                texts = user_texts(frame.context)
                self._latest_turn += 1
                self.create_task(self._answer(texts, self._latest_turn), name="voiceops-turn")
            return

        if isinstance(frame, InterruptionFrame):
            await self._interrupted()

        await self.push_frame(frame, direction)

    async def greet(self) -> None:
        # The dashboard links the live call to its transcript page with this.
        await self._tell_client({"type": "call", "call_id": self.call_id})
        await self._tell_client({"type": "greeting", "text": self.greeting})
        await self.push_frame(TTSSpeakFrame(self.greeting))

    async def _tell_client(self, data: dict) -> None:
        """A side-channel message to the caller's app (not spoken). Ignored on phones."""
        await self.push_frame(RTVIServerMessageFrame(data=data))

    async def reply_played(self, end_frame: Frame) -> None:
        """Called by PlaybackTracker when a reply's end marker has played out."""
        if self._speaking is not None and self._speaking.end_frame_id == end_frame.id:
            self._speaking = None

    async def _interrupted(self) -> None:
        reply, self._speaking = self._speaking, None
        if reply is None:
            return
        metrics.realtime_events_total.labels(self.channel, "interrupted").inc()
        if reply.newly_informed:
            # The readback was cut off: the caller did not hear what they would
            # be agreeing to, so it does not count towards the gate.
            current = await persistence.get_informed_bookings(self.call_id)
            await persistence.set_informed_bookings(self.call_id, current - reply.newly_informed)
            metrics.realtime_events_total.labels(self.channel, "readback_unheard").inc()
            await self._tell_client({"type": "readback_unheard",
                                     "bookings": sorted(reply.newly_informed)})
            logger.info(f"call {self.call_id}: readback of {sorted(reply.newly_informed)} "
                        "interrupted; not confirmable")

    # ---------- A turn ----------

    async def _answer(self, texts: list[str], turn: int) -> None:
        async with self._lock:
            pending = [t for t in texts[self._answered:] if t]
            if not pending:
                return
            message = " ".join(pending)

            with telemetry.span(
                "realtime.turn",
                attributes={"call.id": self.call_id, "call.channel": self.channel,
                            "turn.user_text": message},
            ):
                callers.use(self.caller)
                state = await load_state(self.call_id)
                brief = await focus.brief_for(self.caller.customer, self.call_id)
                try:
                    result = await run_turn(
                        message, llm=get_llm(), history=state.history,
                        informed_bookings=state.informed, flow_id=state.flow_id,
                        flow_state=state.flow_state, call_id=self.call_id, brief=brief,
                    )
                except ProviderError as exc:
                    # Nothing ran (a failure after a tool ran comes back as a
                    # degraded turn instead), so there is nothing to record.
                    logger.warning(f"call {self.call_id}: turn failed: {exc.code}")
                    metrics.realtime_events_total.labels(self.channel, "turn_failed").inc()
                    await self._say(TROUBLE)
                    return

                stale = turn != self._latest_turn
                if stale and not changed_something(result):
                    # The caller has moved on. Answered with what they say next.
                    metrics.realtime_events_total.labels(self.channel, "stale_dropped").inc()
                    return

                # Also counts the turn and stamps it on the "realtime.turn" span.
                await persist(call_id=self.call_id, user_message=message, result=result,
                              providers=stamp_models(active(), result))
                self._answered = len(texts)
                await self._tell_client({
                    "type": "turn",
                    "user": message,
                    "reply": result.reply,
                    "intent": result.intent,
                    "escalated": result.escalated,
                    "awaiting_confirmation": result.awaiting_confirmation,
                    "tool_calls": [i.as_dict() for i in result.tool_invocations],
                    "queued_jobs": result.queued_jobs,
                    "flow": {"id": result.flow_id, "state": result.flow_state},
                    "timings": {"llm_ms": result.llm_ms, "tools_ms": result.tools_ms},
                })

            await self._say(result.reply, newly_informed=result.informed_bookings - state.informed)

    async def _say(self, text: str, *, newly_informed: set[str] | None = None) -> None:
        if not text:
            return
        end = LLMFullResponseEndFrame()
        self._speaking = _Reply(end_frame_id=end.id, newly_informed=newly_informed or set())
        await self.push_frame(LLMFullResponseStartFrame())
        await self.push_frame(LLMTextFrame(text))
        await self.push_frame(end)


class PlaybackTracker(FrameProcessor):
    """After the output transport: tells the brain which replies were fully played."""

    def __init__(self, brain: VoiceOpsBrain, **kwargs) -> None:
        super().__init__(**kwargs)
        self._brain = brain

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMFullResponseEndFrame) and direction == FrameDirection.DOWNSTREAM:
            await self._brain.reply_played(frame)
        await self.push_frame(frame, direction)
