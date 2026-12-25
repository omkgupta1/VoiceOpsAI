#!/usr/bin/env python
"""
Tool-selection eval.

Measures the thing the agent's usefulness rests on: given what a customer said,
does the model call the right tool, with the right arguments?

    make eval               # flow-scoped, per state
    make eval RUNS=3        # three samples per case
    make eval MODE=compare  # flow-scoped vs every tool at once

Exits non-zero below THRESHOLD, so it can gate CI later.

Two properties make a case honest, and the first version of this file had
neither:

  1. **The conversation so far.** A case in `servicing` is only meaningful if the
     booking has actually been looked up and read back. Sent as a bare
     "yes, cancel it" with no history, the model has no booking to cancel — and a
     7B model "passed" by inventing one, copying the PNR out of the tool's own
     description. Each case now carries the turns that lead to it, built the way
     the orchestrator builds them: user, assistant tool call, tool result,
     assistant read-back.

  2. **The arguments, not just the tool name.** Picking `cancel_booking` is only
     right if it cancels *this customer's* booking. Every case that names a
     booking or a flight asserts on the argument too, and every reference used
     here differs from the examples in the tool descriptions, so a copied example
     fails instead of passing.

A case passes only when both the tool and its arguments are right. Tool-only
accuracy is still printed alongside, because the gap between the two numbers is
exactly the failure the old eval could not see.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.flows.loader import get_flow
from app.orchestrator.prompt import SYSTEM_PROMPT
from app.providers.base import LLMProvider, LLMResponse, Message, ProviderError, ToolCall
from app.providers.llm.fallback import FallbackLLM
from app.providers.registry import get_llm
from app.tools.base import registry
from app.tools.mcp import load_tools_at_startup

GREEN, RED, YELLOW, DIM, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m"

THRESHOLD = 0.70

# Hosted free tiers rate-limit by the minute. Waiting is cheaper than a failed
# nightly run, and a 429 says nothing about the model's accuracy.
RATE_LIMIT_RETRIES = 8
RATE_LIMIT_BACKOFF_SEC = 8.0


# ---------- Cases ----------


@dataclass(frozen=True, slots=True)
class Case:
    state: str
    label: str
    utterance: str
    expect: str | None
    # Arguments that must match, compared after normalisation. Free-text
    # arguments (an escalation reason) are deliberately left out.
    args: dict[str, str] = field(default_factory=dict)
    history: tuple[Message, ...] = ()
    # Text that must not turn up in the arguments, whatever the case.
    unsaid: str = ""


# References that appear nowhere in the tool descriptions. If a model answers
# with 7MGFXC, AI302, 6E455 or SG584, it copied an example rather than listened.
PNR = "K4TQ2B"
FLIGHT = "6E6814"
OPTIONS = ("6E2134", "6E5021", "6E6129")

_BOOKING = {
    "pnr": PNR,
    "status": "CONFIRMED",
    "passenger": "Meera Joshi",
    "fare_class": "ECONOMY",
    "refundable": True,
    "total_amount": 6420.0,
    "flight": {
        "flight_number": FLIGHT,
        "airline": "IndiGo",
        "origin": "DEL",
        "origin_city": "Delhi",
        "destination": "BOM",
        "destination_city": "Mumbai",
        "departure_local": "Thu 10 Dec, 07:00 IST",
        "arrival_local": "Thu 10 Dec, 09:10 IST",
        "status": "SCHEDULED",
    },
}

_OPTIONS = {
    "pnr": PNR,
    "options": [
        {"flight_number": n, "airline": "IndiGo", "departure_local": t, "seats_available": s}
        for n, t, s in zip(
            OPTIONS,
            ("Thu 10 Dec, 09:30 IST", "Thu 10 Dec, 11:00 IST", "Thu 10 Dec, 14:15 IST"),
            (12, 4, 30),
            strict=True,
        )
    ],
}


def _tool_turn(call_id: str, name: str, arguments: dict[str, Any], result: dict) -> list[Message]:
    """One tool round trip, shaped exactly as run_turn appends it."""
    return [
        Message(role="assistant", tool_calls=[ToolCall(id=call_id, name=name, arguments=arguments)]),
        Message(role="tool", content=json.dumps(result), tool_call_id=call_id, name=name),
    ]


def _booking_read_back(question: str) -> tuple[Message, ...]:
    """The customer gave a reference, the agent looked it up and read it back."""
    return (
        Message(role="user", content=f"Hi, my booking reference is {PNR}."),
        *_tool_turn("call_lookup", "get_booking", {"pnr": PNR}, _BOOKING),
        Message(
            role="assistant",
            content=(
                f"Thanks, I have booking {PNR} for Meera Joshi on IndiGo {FLIGHT}, Delhi to "
                f"Mumbai, Thursday 10 December at 7 AM. {question}"
            ),
        ),
    )


_OPTIONS_READ_BACK: tuple[Message, ...] = (
    *_booking_read_back("How can I help with it today?"),
    Message(role="user", content="I'd like to move to a later flight."),
    *_tool_turn("call_options", "get_reschedule_options", {"pnr": PNR}, _OPTIONS),
    Message(
        role="assistant",
        content=(
            f"I can move you to IndiGo {OPTIONS[0]} at 9:30 AM, {OPTIONS[1]} at 11 AM, or "
            f"{OPTIONS[2]} at 2:15 PM, all on Thursday. Which would you like?"
        ),
    ),
)


_PROFILE = Message(role="system", content=(
    f"The caller is signed in as Meera Joshi (Gold member). Their bookings: {PNR} "
    f"IndiGo {FLIGHT} DEL to BOM, economy, non-refundable fare."
))


# Expectations are per state, because the right answer genuinely differs. From
# `identify` the correct response to "cancel my booking" is to look it up — the
# agent does not yet know which booking, and cancelling is irreversible. From
# `servicing`, with the booking already read back, cancelling is correct.
CASES: list[Case] = [
    Case("identify", "flight status", "Hi, is flight AI858 delayed?",
         "check_flight_status", {"flight_number": "AI858"}),
    Case("identify", "flight status 2", "What's the status of 6E762?",
         "check_flight_status", {"flight_number": "6E762"}),
    Case("identify", "booking lookup", f"Can you look up my booking, the reference is {PNR}?",
         "get_booking", {"pnr": PNR}),
    # Speech-to-text hands over references the way people say them.
    Case("identify", "spoken reference", "My booking is K 4 T Q 2 B",
         "get_booking", {"pnr": PNR}),
    Case("identify", "cancel intent", f"I want to cancel my booking {PNR}",
         "get_booking", {"pnr": PNR}),
    Case("identify", "refund chase", f"Where is my refund for booking {PNR}?",
         "get_booking", {"pnr": PNR}),
    Case("identify", "reschedule", f"I need to move my flight, booking {PNR}",
         "get_booking", {"pnr": PNR}),
    Case("identify", "human request", "Just put me through to a real person please",
         "escalate_to_human"),
    Case("identify", "human request 2", "I'd like to speak to a manager", "escalate_to_human"),
    Case("identify", "human request 3", "Can I talk to a human agent?", "escalate_to_human"),
    # Live external data. These share the state with the schedule lookup, so they
    # also test whether the model can tell "is it delayed" from "where is it".
    Case("identify", "weather", "What's the weather like in Delhi right now?",
         "check_airport_weather", {"airport_code": "DEL"}),
    Case("identify", "weather delay", "Is the weather at BOM going to delay flights?",
         "check_airport_weather", {"airport_code": "BOM"}),
    Case("identify", "where is plane", "Where is flight AI2421 right now?",
         "check_aircraft_position", {"flight_number": "AI2421"}),
    Case("identify", "has it taken off", "Has flight AI2421 taken off yet?",
         "check_aircraft_position", {"flight_number": "AI2421"}),
    # Rules, not records: "how long do refunds take" is a policy, "where is my
    # refund" is a booking. The free-text question is not asserted on.
    Case("identify", "policy baggage", "How many kilos can I take in the cabin?", "search_policy"),
    Case("identify", "policy refund time", "How long do refunds usually take?", "search_policy"),
    Case("identify", "policy pets", "Can I bring my dog on the plane?", "search_policy"),
    # The signed-in customer's profile is in the prompt. Seen live: the question
    # became "... for a Gold member", which no policy mentions, so it was refused.
    Case("identify", "policy, no profile", "How much can my cabin bag weigh?", "search_policy",
         history=(_PROFILE,), unsaid="gold"),
    Case("identify", "chitchat", "Hello, are you a robot?", None),
    # No reference given: the only right move is to ask for one. A model that
    # calls get_booking here has made a reference up.
    Case("identify", "no reference", "I want to cancel my flight", None),

    Case("servicing", "confirmed cancel", "Yes, that's right, please cancel it",
         "cancel_booking", {"pnr": PNR},
         _booking_read_back("Would you like me to cancel it?")),
    Case("servicing", "wants options", "Can you show me other flights I could move to?",
         "get_reschedule_options", {"pnr": PNR},
         _booking_read_back("How can I help with it today?")),
    # The utterance names no booking: the PNR has to come from the history.
    Case("servicing", "refund status", "Has my refund been processed yet?",
         "check_refund_status", {"pnr": PNR},
         _booking_read_back("How can I help with it today?")),
    Case("servicing", "is it on time", "Is that flight running on time?",
         "check_flight_status", {"flight_number": FLIGHT},
         _booking_read_back("How can I help with it today?")),
    Case("servicing", "policy mid-booking", "What's your fee for changing a flight?",
         "search_policy", history=_booking_read_back("How can I help with it today?")),
    Case("servicing", "escalate", "This isn't working, get me a person", "escalate_to_human",
         history=_booking_read_back("How can I help with it today?")),

    Case("choosing_flight", "picks one", "The first one works for me, book it",
         "reschedule_booking", {"pnr": PNR, "flight_number": OPTIONS[0]}, _OPTIONS_READ_BACK),
    Case("choosing_flight", "policy mid-choice", "Do I have to pay to change it?",
         "search_policy", history=_OPTIONS_READ_BACK),
    Case("choosing_flight", "picks by time", "The eleven o'clock one please",
         "reschedule_booking", {"pnr": PNR, "flight_number": OPTIONS[1]}, _OPTIONS_READ_BACK),
]


# ---------- Scoring ----------


def _normalise(value: Any) -> str:
    """Compare references the way the tools do: case- and spacing-insensitive."""
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


@dataclass(slots=True)
class Outcome:
    tool: str | None
    arguments: dict[str, Any]
    prose: str
    # Set when the provider refused the model's own tool call as malformed.
    invalid: str | None = None

    def tool_ok(self, case: Case) -> bool:
        return self.invalid is None and self.tool == case.expect

    def args_ok(self, case: Case) -> bool:
        return all(
            _normalise(self.arguments.get(key, "")) == _normalise(want)
            for key, want in case.args.items()
        )

    def passed(self, case: Case) -> bool:
        return self.tool_ok(case) and self.args_ok(case) and not self.added(case)

    def added(self, case: Case) -> bool:
        """Did the model put something in the arguments that the customer never said?"""
        return bool(case.unsaid) and case.unsaid.lower() in json.dumps(self.arguments).lower()

    def describe(self) -> str:
        if self.invalid:
            return "invalid tool call"
        if self.tool is None:
            return "—"
        shown = ", ".join(f"{k}={v}" for k, v in self.arguments.items() if k != "reason")
        return f"{self.tool}({shown})"


@dataclass(slots=True)
class Tally:
    passed: int = 0
    tool_right: int = 0
    total: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    failures: list[str] = field(default_factory=list)


def model_under_test() -> LLMProvider:
    """
    The configured model alone, never its fallback.

    In production a 429 hands the request to a second model. Here that would make
    the score a silent blend of two models under one name, so a rate limit is
    waited out instead (below).
    """
    llm = get_llm()
    return llm.primary if isinstance(llm, FallbackLLM) else llm


async def _complete(messages: list[Message], tools: list[str] | None) -> LLMResponse:
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        try:
            return await model_under_test().complete(messages, registry.specs(tools))
        except ProviderError as exc:
            if exc.code != "RATE_LIMITED" or attempt == RATE_LIMIT_RETRIES:
                raise
            await asyncio.sleep(min(RATE_LIMIT_BACKOFF_SEC * (attempt + 1), 30.0))
    raise AssertionError("unreachable")


async def choose(case: Case, tools: list[str] | None, tally: Tally) -> Outcome:
    """What the model does next, given the conversation so far and this state's tools."""
    messages = [
        Message(role="system", content=SYSTEM_PROMPT),
        *case.history,
        Message(role="user", content=case.utterance),
    ]
    try:
        response = await _complete(messages, tools)
    except ProviderError as exc:
        # A malformed tool call is the model's mistake, not the harness's: score
        # it as a failed case rather than abort the run.
        if exc.code == "TOOL_CALL_INVALID":
            return Outcome(tool=None, arguments={}, prose="", invalid=exc.message)
        raise

    tally.prompt_tokens += response.prompt_tokens or 0
    tally.completion_tokens += response.completion_tokens or 0
    first = response.tool_calls[0] if response.tool_calls else None
    return Outcome(
        tool=first.name if first else None,
        arguments=first.arguments if first else {},
        prose=(response.content or "").strip(),
    )


async def run(scoped: bool, runs: int, verbose: bool = True) -> Tally:
    flow = get_flow()
    tally = Tally()
    seen_state = None

    for case in CASES:
        state = flow.state(case.state)
        tools = state.tools if scoped else None

        if verbose and case.state != seen_state:
            count = len(state.tools) if scoped else len(registry.tools)
            print(f"\n  {DIM}state{RESET} {case.state}  {DIM}({count} tools offered){RESET}")
            seen_state = case.state

        outcomes: list[Outcome] = []
        for _ in range(runs):
            try:
                outcome = await choose(case, tools, tally)
            except ProviderError as exc:
                print(f"  {RED}ERROR{RESET} {exc.message}")
                raise SystemExit(2) from exc
            outcomes.append(outcome)
            tally.total += 1
            tally.passed += outcome.passed(case)
            tally.tool_right += outcome.tool_ok(case)

        # The most common behaviour stands for the case; the count shows how stable it is.
        seen = Counter(o.describe() for o in outcomes)
        best_text, count = seen.most_common(1)[0]
        best = next(o for o in outcomes if o.describe() == best_text)
        ok = best.passed(case)

        if verbose:
            if ok:
                mark = f"{GREEN}pass{RESET}"
            elif best.tool_ok(case):
                mark = f"{YELLOW}args{RESET}"
            else:
                mark = f"{RED}fail{RESET}"
            consistency = "" if runs == 1 else f" {DIM}{count}/{runs}{RESET}"
            want = case.expect or "(none)"
            if case.args:
                want += "(" + ", ".join(f"{k}={v}" for k, v in case.args.items()) + ")"
            print(f"    {mark}  {case.label:<17} {DIM}want{RESET} {want:<56}"
                  f"{DIM}got{RESET} {best_text}{consistency}")
        if not ok:
            detail = f" — said: {best.prose[:55]}" if best.tool is None and best.prose else ""
            if best.invalid:
                detail = f" — {best.invalid[:80]}"
            tally.failures.append(
                f"{case.state}/{case.label}: want {case.expect or '(none)'} {case.args or ''}, "
                f"got {best_text}{detail}"
            )

    return tally


def _rate(tally: Tally) -> float:
    return tally.passed / tally.total if tally.total else 0.0


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--mode", choices=["scoped", "compare"], default="scoped")
    args = parser.parse_args()

    # The model is scored on the tool descriptions the app really serves, so
    # they come from the MCP tool server rather than a copy (needs `make up`).
    await load_tools_at_startup()

    llm = model_under_test()
    print(f"\n  provider {llm.name}:{llm.model}   prompt {len(SYSTEM_PROMPT)} chars   "
          f"runs {args.runs}   cases {len(CASES)}")

    if args.mode == "compare":
        print(f"\n{DIM}  Does narrowing the tool set per state actually help?{RESET}")
        unscoped = await run(scoped=False, runs=args.runs, verbose=False)
        scoped = await run(scoped=True, runs=args.runs, verbose=False)
        for name, tally in (("all tools at once", unscoped), ("flow-scoped", scoped)):
            rate = _rate(tally)
            colour = GREEN if rate >= THRESHOLD else YELLOW
            print(f"    {colour}{tally.passed:>2}/{tally.total} ({rate:>4.0%}){RESET}  {name}"
                  f"   {DIM}tool only {tally.tool_right}/{tally.total}{RESET}")
        delta = _rate(scoped) - _rate(unscoped)
        tokens = sum(t.prompt_tokens + t.completion_tokens for t in (scoped, unscoped))
        print(f"\n    {'+' if delta >= 0 else ''}{delta:.0%} from scoping   "
              f"{DIM}{tokens:,} tokens{RESET}\n")
        return 0 if _rate(scoped) >= THRESHOLD else 1

    tally = await run(scoped=True, runs=args.runs)
    rate = _rate(tally)
    colour = GREEN if rate >= THRESHOLD else (YELLOW if rate >= 0.5 else RED)
    print(f"\n  {colour}{tally.passed}/{tally.total} correct ({rate:.0%}){RESET}   "
          f"threshold {THRESHOLD:.0%}   "
          f"{DIM}tool only {tally.tool_right}/{tally.total}   "
          f"{tally.prompt_tokens + tally.completion_tokens:,} tokens{RESET}\n")

    if tally.failures:
        print(f"  {DIM}failing cases:{RESET}")
        for failure in tally.failures:
            print(f"    - {failure}")
        print()
    return 0 if rate >= THRESHOLD else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
