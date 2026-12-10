"""
One conversational turn, shared by every way of talking to the agent.

The text route, the push-to-talk audio route and real-time calls all load the
call's state, run the orchestrator and persist the result the same way. Kept in
one place so the confirmation gate's state (which bookings were read back) and
the transcript cannot drift between channels.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import voiceops_telemetry as telemetry
from voiceops_telemetry import metrics

from app.core import caller, persistence
from app.orchestrator.turn import TurnResult
from app.providers.base import Message


@dataclass(slots=True)
class CallState:
    history: list[Message] = field(default_factory=list)
    informed: set[str] = field(default_factory=set)
    flow_id: str | None = None
    flow_state: str | None = None


async def load_state(call_id: str) -> CallState:
    """Everything the orchestrator needs to continue this call."""
    flow_id, flow_state = await persistence.get_flow_position(call_id)
    return CallState(
        history=to_messages(await persistence.load_history(call_id)),
        informed=await persistence.get_informed_bookings(call_id),
        flow_id=flow_id,
        flow_state=flow_state,
    )


def to_messages(rows: list[dict]) -> list[Message]:
    """
    Rebuild conversation history for the model.

    Only the prose is replayed, not the tool calls: the results are already
    reflected in what the agent said, and replaying them would double the
    context a 7B model has to hold for no extra information.
    """
    return [
        Message(
            role="user" if row["speaker"] == "CUSTOMER" else "assistant",
            content=row["message"],
        )
        for row in rows
        if row["speaker"] in ("CUSTOMER", "AGENT")
    ]


async def persist(
    *,
    call_id: str,
    user_message: str,
    result: TurnResult,
    providers: dict,
    stt_ms: int | None = None,
    tts_ms: int | None = None,
    confidence: float | None = None,
) -> None:
    """Record both halves of a completed exchange and roll it up onto the call."""
    await persistence.set_informed_bookings(call_id, result.informed_bookings)
    await persistence.set_flow_position(call_id, result.flow_id, result.flow_state)
    index = await persistence.next_turn_index(call_id)

    await persistence.record_turn(
        call_id=call_id, turn_index=index, speaker="CUSTOMER", message=user_message,
        intent=result.intent, confidence=confidence, stt_ms=stt_ms, providers=providers,
    )
    await persistence.record_turn(
        call_id=call_id, turn_index=index + 1, speaker="AGENT", message=result.reply,
        tool_calls=[i.as_dict() for i in result.tool_invocations],
        llm_ms=result.llm_ms, tts_ms=tts_ms, providers=providers,
    )

    escalation_reason = next(
        (i.arguments.get("reason") for i in result.tool_invocations
         if i.name == "escalate_to_human"),
        None,
    )
    await persistence.update_call(
        call_id=call_id, intent=result.intent,
        escalated=result.escalated, escalation_reason=escalation_reason,
    )

    who = caller.current()
    if result.escalated:
        # Into the supervisors' queue. The call row only says it was escalated;
        # the ticket is what a person picks up, claims and resolves.
        owner = await persistence.call_owner(call_id)
        await persistence.open_ticket(
            call_id=call_id, customer_id=(owner or {}).get("customer_id"),
            reason=escalation_reason,
        )
    for done in result.tool_invocations:
        # Changes the agent made, for the admin's audit log next to the ones
        # people made with buttons.
        if done.ok and done.name in ("cancel_booking", "reschedule_booking"):
            await persistence.audit(
                action="booking.cancelled" if done.name == "cancel_booking"
                else "booking.rescheduled",
                target_type="booking", target_id=str(done.arguments.get("pnr", "")).upper(),
                details={"call_id": call_id, "arguments": done.arguments},
                actor_id=who.user, actor_role=who.role, source="voice",
            )

    record_outcome(call_id, result)


def stamp_models(providers: dict[str, str], result: TurnResult) -> dict[str, str]:
    """
    Record which model actually answered, next to the one configured.

    With a fallback in place these differ whenever the free tier pushed back, and
    a transcript that names only the configured model would misattribute every
    answer the fallback gave.
    """
    stamped = dict(providers)
    if result.models_used:
        stamped["llm_used"] = ",".join(result.models_used)
    if result.degraded:
        stamped["llm_degraded"] = "true"
    return stamped


def record_outcome(call_id: str, result: TurnResult) -> None:
    """
    Stamp the finished turn onto the request span, and count it.

    The attributes go on the span FastAPI already opened for this request rather
    than on a span of their own: a child span holding nothing but attributes adds
    a row to every trace and tells you nothing the parent could not.

    Every path (text, push-to-talk audio, real-time calls) reaches this through
    `persist`, so text turns and voice turns are
    measured the same way — a metric that only counted one of them would quietly
    under-report exactly as soon as the other got used.
    """
    escalated = result.escalated
    outcome = (
        "escalated" if escalated
        else "degraded" if result.degraded
        else "answered" if result.reply
        else "failed"
    )
    metrics.turns_total.labels(outcome).inc()

    span = telemetry.current_span()
    span.set_attribute("call.id", call_id)
    span.set_attribute("turn.outcome", outcome)
    span.set_attribute("turn.intent", result.intent or "")
    span.set_attribute("turn.escalated", escalated)
    span.set_attribute("turn.awaiting_confirmation", result.awaiting_confirmation)
    span.set_attribute("turn.iterations", result.iterations)
    span.set_attribute("turn.llm_ms", result.llm_ms)
    span.set_attribute("turn.tools_ms", result.tools_ms)
    span.set_attribute("flow.id", result.flow_id or "")
    span.set_attribute("flow.state", result.flow_state or "")
    span.set_attribute("turn.tools_called", [i.name for i in result.tool_invocations])
    span.set_attribute("turn.models_used", result.models_used)
    span.set_attribute("turn.degraded", result.degraded)
    if result.queued_jobs:
        # The link from a call to the background work it spawned. Those job spans
        # arrive later, under this same trace.
        span.set_attribute("turn.queued_job_ids", [j["job_id"] for j in result.queued_jobs])
