"""
Real-time calls: the rules the brain adds on top of an ordinary turn.

Driven directly, without a Pipecat pipeline or any network: the orchestrator,
persistence and the model are replaced, and what the brain would push to the
speaker is collected. The Pipecat plumbing itself (VAD, transport, barge-in)
is exercised end to end by `make test-realtime` against a running service.
"""

from __future__ import annotations

import io
import wave

import pytest
from app.orchestrator.session import CallState
from app.orchestrator.turn import ToolInvocation, TurnResult
from app.providers.base import ProviderError
from app.realtime import brain as brain_module
from app.realtime.brain import TROUBLE, VoiceOpsBrain, changed_something, user_texts
from app.realtime.services import wav_to_pcm
from pipecat.frames.frames import LLMFullResponseEndFrame, LLMTextFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame


class World:
    """The call's stored state, and what the brain did with it."""

    def __init__(self) -> None:
        self.informed: set[str] = set()
        self.persisted: list[str] = []
        self.spoken: list[str] = []
        self.messages: list[dict] = []
        self.result: TurnResult | Exception = TurnResult(reply="Done.", intent=None,
                                                         escalated=False)


@pytest.fixture
def world(monkeypatch) -> World:
    w = World()

    async def load_state(call_id):
        return CallState(informed=set(w.informed))

    async def run_turn(message, **kwargs):
        if isinstance(w.result, Exception):
            raise w.result
        return w.result

    async def persist(*, call_id, user_message, result, providers):
        w.persisted.append(user_message)
        w.informed = set(result.informed_bookings)

    async def get_informed(call_id):
        return set(w.informed)

    async def set_informed(call_id, informed):
        w.informed = set(informed)

    monkeypatch.setattr(brain_module, "load_state", load_state)
    monkeypatch.setattr(brain_module, "run_turn", run_turn)
    monkeypatch.setattr(brain_module, "persist", persist)
    monkeypatch.setattr(brain_module, "get_llm", lambda: None)
    monkeypatch.setattr(brain_module.persistence, "get_informed_bookings", get_informed)
    monkeypatch.setattr(brain_module.persistence, "set_informed_bookings", set_informed)
    return w


@pytest.fixture
def agent(world) -> VoiceOpsBrain:
    instance = VoiceOpsBrain("call-1", channel="test")
    instance.last_end: LLMFullResponseEndFrame | None = None

    async def push_frame(frame, direction=None):
        if isinstance(frame, LLMTextFrame):
            world.spoken.append(frame.text)
        elif isinstance(frame, RTVIServerMessageFrame):
            world.messages.append(frame.data)
        elif isinstance(frame, LLMFullResponseEndFrame):
            instance.last_end = frame

    instance.push_frame = push_frame
    return instance


def readback(pnr: str) -> TurnResult:
    return TurnResult(
        reply=f"Booking {pnr} is on AI858 tomorrow. Shall I cancel it?",
        intent=None, escalated=False, informed_bookings={pnr},
        tool_invocations=[ToolInvocation("get_booking", {"pnr": pnr}, True, 5)],
    )


async def answer(agent: VoiceOpsBrain, *texts: str) -> None:
    agent._latest_turn += 1
    await agent._answer(list(texts), agent._latest_turn)


# ---------- The gate under barge-in ----------


async def test_an_interrupted_readback_does_not_count(agent, world) -> None:
    world.result = readback("K4TQ2B")
    await answer(agent, "look up K4TQ2B")
    assert world.informed == {"K4TQ2B"}

    await agent._interrupted()  # the caller talked over it

    assert world.informed == set()
    assert {"type": "readback_unheard", "bookings": ["K4TQ2B"]} in world.messages


async def test_a_readback_that_finished_playing_counts(agent, world) -> None:
    world.result = readback("K4TQ2B")
    await answer(agent, "look up K4TQ2B")

    await agent.reply_played(agent.last_end)
    await agent._interrupted()  # a later interruption of something else

    assert world.informed == {"K4TQ2B"}


async def test_only_the_interrupted_turns_bookings_are_taken_back(agent, world) -> None:
    world.informed = {"AAAAAA"}  # heard properly on an earlier turn
    world.result = readback("K4TQ2B")
    world.result.informed_bookings = {"AAAAAA", "K4TQ2B"}
    await answer(agent, "and K4TQ2B?")

    await agent._interrupted()

    assert world.informed == {"AAAAAA"}


async def test_another_replys_end_marker_does_not_count_as_this_one(agent, world) -> None:
    world.result = readback("K4TQ2B")
    await answer(agent, "look up K4TQ2B")

    await agent.reply_played(LLMFullResponseEndFrame())  # some other reply's end
    await agent._interrupted()

    assert world.informed == set()


# ---------- Stale turns ----------


async def test_an_answer_overtaken_by_the_caller_is_dropped(agent, world) -> None:
    world.result = readback("K4TQ2B")
    agent._latest_turn = 2  # the caller has started another turn meanwhile

    await agent._answer(["look up K4TQ2B"], 1)

    assert world.spoken == []
    assert world.persisted == []
    assert world.informed == set()


async def test_dropped_words_are_answered_with_the_next_turn(agent, world) -> None:
    agent._latest_turn = 2
    await agent._answer(["look up K4TQ2B"], 1)  # dropped

    await agent._answer(["look up K4TQ2B", "actually, is it on time?"], 2)

    assert world.persisted == ["look up K4TQ2B actually, is it on time?"]


async def test_a_change_is_never_dropped_even_if_overtaken(agent, world) -> None:
    world.result = TurnResult(
        reply="Your booking is cancelled.", intent=None, escalated=False,
        tool_invocations=[ToolInvocation("cancel_booking", {"pnr": "K4TQ2B"}, True, 9)],
    )
    agent._latest_turn = 2

    await agent._answer(["yes cancel it"], 1)

    assert world.spoken == ["Your booking is cancelled."]
    assert world.persisted == ["yes cancel it"]


async def test_answered_words_are_not_answered_twice(agent, world) -> None:
    await answer(agent, "hello")
    await answer(agent, "hello", "is AI858 on time?")

    assert world.persisted == ["hello", "is AI858 on time?"]


# ---------- Failures ----------


async def test_a_model_failure_apologises_and_records_nothing(agent, world) -> None:
    world.result = ProviderError("groq", "rate limited", retryable=True, code="RATE_LIMITED")

    await answer(agent, "is AI858 on time?")

    assert world.spoken == [TROUBLE]
    assert world.persisted == []


async def test_each_turn_is_reported_to_the_dashboard(agent, world) -> None:
    world.result = readback("K4TQ2B")
    await answer(agent, "look up K4TQ2B")

    [turn] = [m for m in world.messages if m["type"] == "turn"]
    assert turn["user"] == "look up K4TQ2B"
    assert turn["tool_calls"][0]["name"] == "get_booking"


# ---------- Helpers ----------


def test_user_texts_reads_plain_and_multipart_messages() -> None:
    context = LLMContext()
    context.add_message({"role": "user", "content": "first"})
    context.add_message({"role": "assistant", "content": "reply"})
    context.add_message({"role": "user", "content": [{"type": "text", "text": "second"}]})

    assert user_texts(context) == ["first", "second"]


def test_changed_something_means_a_successful_mutation_or_a_queued_one() -> None:
    def result(*invocations, queued=None):
        return TurnResult(reply="", intent=None, escalated=False,
                          tool_invocations=list(invocations), queued_jobs=queued or [])

    assert not changed_something(result(ToolInvocation("get_booking", {}, True, 1)))
    assert not changed_something(result(ToolInvocation("cancel_booking", {}, False, 1)))
    assert changed_something(result(ToolInvocation("cancel_booking", {}, True, 1)))
    assert changed_something(result(queued=[{"job_id": "j", "tool": "cancel_booking"}]))


def test_wav_to_pcm_keeps_rate_and_samples() -> None:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(22050)
        out.writeframes(b"\x01\x00" * 100)

    pcm, rate, channels = wav_to_pcm(buffer.getvalue())

    assert (len(pcm), rate, channels) == (200, 22050, 1)
