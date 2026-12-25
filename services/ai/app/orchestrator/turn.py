"""
The turn orchestrator.

One customer utterance in, one agent reply out, with any number of tool calls in
between. This is the loop described in overview.md §3.1.

Two things it guarantees:

  * The loop is bounded. A model that keeps asking for tools stops after
    `max_tool_iterations` and is made to answer, rather than spinning until some
    unrelated timeout fires.
  * A tool failure never aborts the turn. The failure is handed back to the model
    as a tool result so it can explain the problem to the customer — which is the
    reason for putting a language model in front of an API in the first place.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import voiceops_telemetry as telemetry
from voiceops_telemetry import metrics

from app.config import settings
from app.core import caller
from app.core.queue import enqueue_retry
from app.flows.loader import get_flow
from app.orchestrator import policy
from app.orchestrator.prompt import SYSTEM_PROMPT
from app.providers.base import LLMProvider, Message, ProviderError
from app.tools import confirmation
from app.tools.base import ToolResult, registry

# Which tool defines the intent of a turn. Derived from what the model actually
# did rather than asked for separately: one fewer model call, and it cannot
# disagree with the action that was taken.
_TOOL_INTENTS = {
    "check_flight_status": "CHECK_FLIGHT_STATUS",
    "get_booking": "GET_BOOKING_DETAILS",
    "cancel_booking": "CANCEL_BOOKING",
    "get_reschedule_options": "RESCHEDULE_FLIGHT",
    "reschedule_booking": "RESCHEDULE_FLIGHT",
    "check_refund_status": "CHECK_REFUND_STATUS",
    "escalate_to_human": "SPEAK_TO_HUMAN",
    "search_policy": "ASK_POLICY",
}


@dataclass(slots=True)
class ToolInvocation:
    name: str
    arguments: dict[str, Any]
    ok: bool
    duration_ms: int
    error_code: str | None = None
    error_message: str | None = None
    # The policy sections an answer rests on, for the transcript.
    citations: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            **({"citations": self.citations} if self.citations else {}),
            "name": self.name,
            "arguments": self.arguments,
            "ok": self.ok,
            "duration_ms": self.duration_ms,
            "error_code": self.error_code,
            "error_message": self.error_message,
        }


# Tools whose success means the customer has now heard a booking's details read
# back to them. Only after that can a change to it be confirmed.
_SURFACING_TOOLS = {"get_booking", "get_reschedule_options"}


@dataclass(slots=True)
class TurnResult:
    reply: str
    intent: str | None
    escalated: bool
    tool_invocations: list[ToolInvocation] = field(default_factory=list)
    llm_ms: int = 0
    tools_ms: int = 0
    total_ms: int = 0
    iterations: int = 0
    provider: str = ""
    model: str = ""
    # Set when the loop hit its cap, so the dashboard can distinguish "answered"
    # from "gave up asking for tools".
    truncated: bool = False
    # Booking references whose details have been read back to the customer at
    # some point in this call. Persisted on the call and handed back next turn.
    informed_bookings: set[str] = field(default_factory=set)
    # True when this turn was spent asking for confirmation rather than acting.
    awaiting_confirmation: bool = False
    # Operations that failed transiently and were handed to the queue to finish.
    queued_jobs: list[dict[str, Any]] = field(default_factory=list)
    # Where the conversation sits in its flow, carried to the next turn.
    flow_id: str = ""
    flow_state: str = ""
    # Every model that answered a call in this turn, in order ("groq:model").
    # More than one means the fallback took over part-way.
    models_used: list[str] = field(default_factory=list)
    # True when the model failed after a tool had already run, so the reply was
    # written from what the tools did rather than by the model.
    degraded: bool = False


# Said to the customer when the model produced no usable text. Better a plain
# apology than an empty response played as silence down the line.
_FALLBACK_REPLY = (
    "Sorry, I ran into a problem handling that. Let me pass you to a colleague."
)


# Said as the call is handed over. Not left to the model: asked for a reply with
# no tools left to offer, it has read the tool's JSON result out to the customer.
_HANDING_OVER = (
    "I'm passing you to one of my colleagues now. They can see this conversation, "
    "so you won't have to repeat yourself."
)

# Every reply once the call has been handed over.
_WITH_A_PERSON = (
    "I've passed this to one of my colleagues, and they'll take it from here. "
    "I can't help any further on this call myself."
)


# Returned to the model in place of running a blocked mutating tool. Phrased as
# an instruction because the model reads it as the result of its own call and
# needs to know what to do next.
_NEEDS_READBACK = (
    "CONFIRMATION_REQUIRED: nothing has been changed. You have not yet read this "
    "booking's details back to the customer. Look the booking up, tell them the "
    "flight and the date, and ask them to confirm. Only call this tool after they "
    "have answered."
)

def _reply_from_invocations(invocations: list[ToolInvocation]) -> str:
    """
    What to tell the customer when the model is unavailable but tools already ran.

    Built only from what the tools reported, never from what the model intended:
    if a booking was changed, the customer must hear that it was, and if nothing
    was, they must not be told otherwise.
    """
    said: list[str] = []
    for invocation in invocations:
        pnr = _identifier(invocation.arguments.get("pnr"))
        if invocation.error_code == "QUEUED_FOR_RETRY":
            said.append(
                f"Your request for booking {pnr} is in hand and will be completed "
                "automatically, so you don't need to call back."
            )
        elif invocation.ok and invocation.name == "cancel_booking":
            said.append(f"Booking {pnr} has been cancelled.")
        elif invocation.ok and invocation.name == "reschedule_booking":
            flight = _identifier(invocation.arguments.get("flight_number"))
            said.append(f"Booking {pnr} has been moved to flight {flight}.")
    if not said:
        return _FALLBACK_REPLY
    return " ".join(said) + " I'm having a technical problem, so I can't say more right now."


def _identifier(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


_SAME_TURN = (
    "CONFIRMATION_REQUIRED: nothing has been changed. You have just looked this "
    "booking up, so the customer has not heard the details yet. Read them back now "
    "and ask them to confirm. Call this tool only after they answer."
)

_NOT_ALONE = (
    "CONFIRMATION_REQUIRED: nothing has been changed. Something else was done "
    "this turn before this change, so it no longer answers what the customer just "
    "agreed to. Tell them what happened, ask them to confirm the change again, "
    "and on their yes call this tool straight away, before anything else."
)


async def run_turn(
    user_message: str,
    *,
    llm: LLMProvider,
    history: list[Message] | None = None,
    informed_bookings: set[str] | None = None,
    flow_id: str | None = None,
    flow_state: str | None = None,
    call_id: str | None = None,
    brief: str | None = None,
) -> TurnResult:
    started = time.perf_counter()

    flow = get_flow(flow_id)
    current_state = flow_state if flow_state in flow.states else flow.initial

    # A person has the conversation now. The model has no tools here, so anything
    # it said would be invented, and it did say things: seen live, it offered two
    # flights that nobody had looked up.
    if flow.state(current_state).terminal and not flow.state(current_state).tools:
        return TurnResult(
            reply=_WITH_A_PERSON, intent=None, escalated=False,
            total_ms=int((time.perf_counter() - started) * 1000),
            informed_bookings=set(informed_bookings or ()),
            flow_id=flow.id, flow_state=current_state,
        )

    # A state's `purpose` is documentation for whoever reads the YAML. It is
    # deliberately NOT appended to the system prompt: adding that one line cost
    # 28% of tool-selection accuracy with all tools offered, and 12% when
    # scoped, on the same eval suite. The narrowed tool list already tells the
    # model what it may do here, and it tells it far more cheaply than prose.
    messages: list[Message] = [Message(role="system", content=SYSTEM_PROMPT)]
    if brief:
        # Who the signed-in caller is and what they've booked (customers only).
        messages.append(Message(role="system", content=brief))
    messages.extend(history or [])
    messages.append(Message(role="user", content=user_message))
    invocations: list[ToolInvocation] = []
    llm_ms = tools_ms = iterations = 0
    awaiting_confirmation = False
    queued_jobs: list[dict[str, Any]] = []
    informed: set[str] = set(informed_bookings or ())
    # Bookings the customer had heard about before this turn began. Only these
    # can be changed now: one first described this turn has not been agreed to.
    informed_before: frozenset[str] = frozenset(informed)
    # Tools that actually executed this turn, as opposed to ones that were blocked.
    executed_this_turn = 0
    # What ran this turn, as (booking it concerned, whether it changed anything).
    ran_this_turn: list[tuple[str, bool]] = []
    # What each policy search this turn found, ready to be said.
    policy_replies: list[str] = []
    provider = model = ""
    models_used: list[str] = []
    truncated = False
    reply: str | None = None
    # Set when the model fails after a tool has already run this turn.
    degraded = False

    for iteration in range(1, max(settings.max_tool_iterations, 1) + 1):
        iterations = iteration
        # On the final pass, withhold the tools entirely. Asking a model to
        # "stop calling tools" is unreliable; removing them is not.
        offer_tools = iteration < settings.max_tool_iterations

        # Recomputed each pass: a tool call can move the conversation to a new
        # state, and the next choice must be made from that state's tools.
        specs = registry.specs(flow.state(current_state).tools) if offer_tools else None

        # A provider failure before any tool has run fails the whole turn, and
        # that is the truth: nothing happened, and the caller can retry. After a
        # tool has run it is not. A booking may already be cancelled or moved,
        # and failing the request would tell the customer "error" about a change
        # that went through, and drop the turn from the transcript. Seen live:
        # a 429 on the call that writes the reply, after a reschedule had run.
        try:
            with telemetry.span(
                "llm.complete",
                kind=telemetry.SpanKind.CLIENT,
                attributes={
                    "llm.iteration": iteration,
                    "llm.tools_offered": len(specs) if specs else 0,
                    "flow.state": current_state,
                },
            ) as llm_span:
                response = await llm.complete(messages, specs)
                llm_span.set_attribute("llm.provider", response.provider)
                llm_span.set_attribute("llm.model", response.model)
                llm_span.set_attribute("llm.duration_ms", response.duration_ms)
                llm_span.set_attribute("llm.wants_tools", response.wants_tools)
                if response.wants_tools:
                    llm_span.set_attribute(
                        "llm.tools_requested", [c.name for c in response.tool_calls]
                    )
        except ProviderError:
            if executed_this_turn == 0:
                raise
            degraded = True
            break

        metrics.voice_stage_seconds.labels("llm", response.provider).observe(
            response.duration_ms / 1000
        )
        llm_ms += response.duration_ms
        provider, model = response.provider, response.model
        if (used := f"{response.provider}:{response.model}") not in models_used:
            models_used.append(used)

        if not response.wants_tools:
            reply = (response.content or "").strip() or None
            if (
                reply is not None and offer_tools and not invocations
                and policy.TOOL in flow.state(current_state).tools
                and policy.states_a_rule(reply)
            ):
                # A policy stated from the model's own knowledge, or half
                # remembered from earlier. Dropped unsaid, and looked up instead.
                metrics.policy_answers_total.labels("forced_search").inc()
                reply = None
                response.tool_calls = [policy.forced_search(user_message, history or [])]
            else:
                break

        messages.append(
            Message(role="assistant", content=response.content, tool_calls=response.tool_calls)
        )

        for call in response.tool_calls:
            tool = registry.get(call.name)

            # ---- The confirmation gate ----
            #
            # A state-changing tool runs only when both hold:
            #
            #   1. The customer has already had this booking's details read back
            #      to them, on an earlier turn of this call.
            #   2. Nothing else has happened yet this turn, except read-only
            #      lookups of this same booking. So the call is a direct response
            #      to what the customer just said, not the tail of some other
            #      action the model took on its own initiative.
            #
            # Together those mean the customer heard what would happen and then
            # asked for it. Either alone is not enough: (1) without (2) lets the
            # model wander off and cancel, and (2) without (1) lets it cancel a
            # booking the customer has never had described to them.
            #
            # (2) used to be "no other tool at all", which deadlocked: models
            # routinely re-run get_booking on the "yes" turn to double-check, the
            # change was blocked, they read it back again, the customer said yes
            # again, forever. Re-reading a booking already agreed to does not
            # weaken consent; looking one up for the first time and changing it
            # in the same breath is what (1) still refuses.
            #
            # Enforced here, not in the prompt, because an irreversible action
            # cannot rest on a model choosing to comply. The first version of
            # this code trusted the prompt and cancelled a real booking without
            # ever asking.
            if tool is not None and tool.mutating:
                pnr = str(call.arguments.get("pnr", "")).upper()
                blocked_reason = None
                if pnr not in informed_before:
                    # Surfaced this turn: read back, but not yet agreed to.
                    blocked_reason = _SAME_TURN if pnr in informed else _NEEDS_READBACK
                elif any(mutated or about != pnr for about, mutated in ran_this_turn):
                    blocked_reason = _NOT_ALONE

                if blocked_reason is not None:
                    awaiting_confirmation = True
                    # Counted so the gate is observable. A structural rule that
                    # nobody can see firing is one nobody notices has stopped.
                    metrics.confirmation_gate_total.labels(
                        "needs_readback" if blocked_reason is _NEEDS_READBACK else "same_turn"
                    ).inc()
                    metrics.tool_calls_total.labels(call.name, "blocked").inc()
                    invocations.append(
                        ToolInvocation(
                            name=call.name,
                            arguments=call.arguments,
                            ok=False,
                            duration_ms=0,
                            error_code="CONFIRMATION_REQUIRED",
                            error_message="Blocked pending customer confirmation",
                        )
                    )
                    messages.append(
                        Message(
                            role="tool",
                            content=blocked_reason,
                            tool_call_id=call.id,
                            name=call.name,
                        )
                    )
                    continue

            # The gate passed. Sign that, so the tool server — which will not
            # change a booking on anyone else's word — can check it. Bound to this
            # tool and this booking, valid for a minute.
            token = None
            if tool is not None and tool.mutating:
                token = confirmation.mint(
                    settings.tools_confirmation_secret,
                    call.name,
                    str(call.arguments.get("pnr", "")),
                    # Bound to the customer this conversation is scoped to.
                    customer=caller.current().customer or "",
                )

            with telemetry.span(
                f"tool {call.name}",
                attributes={
                    "tool.name": call.name,
                    "tool.mutating": bool(tool and tool.mutating),
                    "tool.arguments": json.dumps(call.arguments, default=str),
                },
            ) as tool_span:
                result: ToolResult = await registry.run(
                    call.name, call.arguments, confirmation=token
                )
                tool_span.set_attribute("tool.ok", result.ok)
                tool_span.set_attribute("tool.duration_ms", result.duration_ms)
                if not result.ok:
                    # A tool failure travels as a return value, never an
                    # exception, so nothing here raises for the span to catch.
                    telemetry.fail(
                        tool_span,
                        result.error_message or "tool failed",
                        code=result.error_code,
                    )
                    tool_span.set_attribute("error.retryable", bool(result.retryable))

            metrics.tool_calls_total.labels(call.name, "ok" if result.ok else "error").inc()
            metrics.tool_duration_seconds.labels(call.name).observe(result.duration_ms / 1000)
            if not result.ok:
                metrics.upstream_errors_total.labels(
                    # TOOLS_* means the tool server itself failed; anything else
                    # is the flight service's error, passed through it.
                    "mcp-tools" if (result.error_code or "").startswith("TOOLS_")
                    else "flight-api",
                    "RETRYABLE" if result.retryable else "PERMANENT",
                    result.error_code or "UNKNOWN",
                ).inc()

            executed_this_turn += 1
            ran_this_turn.append(
                (str(call.arguments.get("pnr", "")).upper(), bool(tool and tool.mutating))
            )

            # A confirmed change that failed for a transient reason is handed to
            # the queue rather than lost. The customer already said yes; the
            # flight service being briefly unreachable is not their problem, and
            # asking them to call back and repeat an instruction they have
            # already given is the failure the queue exists to prevent.
            if tool is not None and tool.mutating and not result.ok and result.retryable:
                queued = await enqueue_retry(
                    tool=call.name, arguments=call.arguments, call_id=call_id,
                    error=result.error_message or result.error_code or "unknown",
                )
                if queued is not None:
                    queued_jobs.append({"job_id": queued.id, "tool": call.name})
                    # Tell the model what actually happened, so it can tell the
                    # customer the truth: the request is in hand, not lost.
                    messages.append(
                        Message(
                            role="tool",
                            content=(
                                "QUEUED_FOR_RETRY: the service is temporarily unavailable, "
                                "so this request has been queued and will be completed "
                                "automatically. Reassure the customer that it is in hand "
                                "and that they do not need to call back. Do not call this "
                                "tool again."
                            ),
                            tool_call_id=call.id,
                            name=call.name,
                        )
                    )
                    invocations.append(
                        ToolInvocation(
                            name=call.name, arguments=call.arguments, ok=False,
                            duration_ms=result.duration_ms,
                            error_code="QUEUED_FOR_RETRY",
                            error_message=result.error_message,
                        )
                    )
                    # Consent was given and is now owned by the job.
                    informed.discard(str(call.arguments.get("pnr", "")).upper())
                    continue

            # A successful lookup is what makes a later change confirmable.
            if (
                result.ok
                and call.name in _SURFACING_TOOLS
                and (pnr_value := str(call.arguments.get("pnr", "")).upper())
            ):
                informed.add(pnr_value)

            # Consent is spent on use. A booking that was just changed must be
            # looked up and confirmed again before it can be changed a second time.
            if tool is not None and tool.mutating:
                informed.discard(str(call.arguments.get("pnr", "")).upper())
                awaiting_confirmation = False

            # Advance the flow on what actually happened, not on what was asked
            # for. A failed lookup must not open up tools that assume it worked.
            if (moved := flow.next_state(current_state, call.name, result.ok)) is not None:
                current_state = moved

            if call.name == policy.TOOL:
                metrics.policy_answers_total.labels(policy.outcome(result)).inc()

            tools_ms += result.duration_ms
            invocations.append(
                ToolInvocation(
                    name=call.name,
                    arguments=call.arguments,
                    ok=result.ok,
                    duration_ms=result.duration_ms,
                    error_code=result.error_code,
                    error_message=result.error_message,
                    citations=policy.citations(call.name, result),
                )
            )
            if call.name == policy.TOOL:
                policy_replies.append(policy.reply(result))
            messages.append(
                Message(
                    role="tool",
                    content=policy.told(result) if call.name == policy.TOOL
                    else result.to_model_content(),
                    tool_call_id=call.id,
                    name=call.name,
                )
            )
        # Only the policies were asked, and they have answered: going back to the
        # model would cost another second of silence for nothing.
        if (
            policy_replies and all(i.name == policy.TOOL for i in invocations)
            and not policy.may_ask_more(user_message)
        ):
            break
        if (
            any(i.name == "escalate_to_human" and i.ok for i in invocations)
            and all(i.name in ("escalate_to_human", policy.TOOL) for i in invocations)
        ):
            reply = _HANDING_OVER
            break
    else:
        truncated = True

    if policy_replies and all(i.name == policy.TOOL for i in invocations):
        # Nothing but policy happened, so anything the model added is unfounded.
        reply = policy.compose(policy_replies, None)
        degraded = False
    elif reply is None and degraded:
        # The model is unavailable; asking it again would only fail again.
        reply = _reply_from_invocations(invocations)
    elif reply is None:
        # Either the loop ran out, or the model returned tool calls with no prose.
        # Ask once more with no tools available; if that also fails, say what the
        # tools did rather than play silence.
        try:
            final = await llm.complete(messages, None)
            llm_ms += final.duration_ms
            reply = (final.content or "").strip() or _FALLBACK_REPLY
        except ProviderError:
            degraded = True
            reply = _reply_from_invocations(invocations)

    if policy_replies and any(i.name != policy.TOOL for i in invocations):
        reply = policy.compose(policy_replies, reply)

    escalated = any(i.name == "escalate_to_human" and i.ok for i in invocations)

    intent = None
    for invocation in reversed(invocations):
        if invocation.name in _TOOL_INTENTS:
            intent = _TOOL_INTENTS[invocation.name]
            break

    return TurnResult(
        reply=reply,
        intent=intent,
        escalated=escalated,
        tool_invocations=invocations,
        llm_ms=llm_ms,
        tools_ms=tools_ms,
        total_ms=int((time.perf_counter() - started) * 1000),
        iterations=iterations,
        provider=provider,
        model=model,
        truncated=truncated,
        informed_bookings=informed,
        awaiting_confirmation=awaiting_confirmation,
        queued_jobs=queued_jobs,
        flow_id=flow.id,
        flow_state=current_state,
        models_used=models_used,
        degraded=degraded,
    )
