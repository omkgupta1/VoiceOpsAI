"""
What the customer hears about policy is the checked answer, whatever the model does.
"""

from __future__ import annotations

import pytest
from app.flows.loader import get_flow
from app.orchestrator import policy
from app.orchestrator.turn import run_turn
from app.providers.base import Message
from app.tools.base import ToolResult

SAID = "Here's what our baggage policy says. Your cabin bag can weigh up to 7 kilograms."
CITATION = {"section": "BAG-1", "title": "Cabin baggage allowance", "policy": "Baggage policy",
            "quote": "one cabin bag of up to 7 kilograms"}
FOUND = ToolResult.success({"covered": True, "outcome": "answered", "answer": SAID,
                            "citations": [CITATION]})


async def test_the_checked_answer_is_said_word_for_word(scripted, call, tool_results) -> None:
    tool_results["search_policy"] = FOUND
    llm = scripted([call("search_policy", question="cabin bag?")], "Take twenty kilos, why not.")

    result = await run_turn("how heavy can my cabin bag be?", llm=llm)

    assert result.reply == SAID
    assert llm.calls_seen == 1  # the model never gets to rephrase it
    assert result.intent == "ASK_POLICY"
    assert result.tool_invocations[0].as_dict()["citations"] == [CITATION]


async def test_a_policy_stated_without_looking_is_replaced_by_a_search(
    scripted, tool_calls, tool_results
) -> None:
    tool_results["search_policy"] = FOUND
    llm = scripted("You can bring a 10 kilo cabin bag.")

    result = await run_turn("and for my cabin bag?", llm=llm,
                            history=[Message(role="user", content="What can I check in?"),
                                     Message(role="assistant", content="15 kilograms.")])

    assert result.reply == SAID
    # A follow-up means little alone, so the question before it goes along.
    assert tool_calls == [("search_policy",
                           {"question": "What can I check in? and for my cabin bag?"}, None)]


@pytest.mark.parametrize("failure", [
    ToolResult.failure("POLICY_UNAVAILABLE", "down", retryable=True),
    ToolResult.failure("POLICY_NOT_CONFIGURED", "not set up"),
])
async def test_when_the_search_is_down_nobody_guesses(scripted, call, tool_results, failure) -> None:
    tool_results["search_policy"] = failure
    llm = scripted([call("search_policy", question="cabin bag?")], "Probably 7 kilos.")
    assert (await run_turn("cabin bag?", llm=llm)).reply == policy.UNAVAILABLE


async def test_the_other_half_of_a_question_is_not_dropped(scripted, call, tool_results) -> None:
    """Seen live: the fee was answered and the flight status forgotten."""
    tool_results["search_policy"] = FOUND
    llm = scripted([call("search_policy", question="cabin bag?")],
                   [call("check_flight_status", flight_number="AI858")],
                   "AI858 is on time. Your bag can be 9 kilos. Anything else?")

    result = await run_turn("how heavy can my bag be, and is AI858 on time?", llm=llm)

    # The checked words, then the model's own part without its restated policy.
    assert result.reply == f"{SAID} AI858 is on time. Anything else?"
    assert result.tool_invocations[0].citations == [CITATION]
    seen = next(m.content for m in llm.seen[1] if m.role == "tool")
    assert seen.startswith("ANSWERED")


def test_the_offer_of_a_person_is_made_once_and_last() -> None:
    refused = "I can't confirm it. Would you like me to put you through to a person?"
    assert policy.compose(
        [refused], "Would you like me to put you through to a person? Your flight is on time."
    ) == "I can't confirm it. Your flight is on time. Would you like me to put you through to a person?"
    # One question at a time: the one about the booking matters more.
    assert policy.compose([refused], "It's booked for Monday. Shall I cancel it?") == (
        "I can't confirm it. It's booked for Monday. Shall I cancel it?")


async def test_nothing_else_asked_means_nothing_else_said(scripted, call, tool_results) -> None:
    tool_results["search_policy"] = FOUND
    llm = scripted([call("search_policy", question="bags?")], "OK. Also, drinks are free.")
    assert (await run_turn("one bag and a laptop, is that fine?", llm=llm)).reply == SAID


async def test_a_policy_answer_survives_the_model_failing_after_it(
    scripted, call, tool_results
) -> None:
    from app.providers.base import ProviderError

    tool_results["search_policy"] = FOUND
    llm = scripted([call("search_policy", question="bags?")])
    first = llm.complete

    async def complete(messages, tools=None):
        if llm.calls_seen:
            raise ProviderError("RATE_LIMITED", "busy", retryable=True)
        return await first(messages, tools)

    llm.complete = complete
    assert (await run_turn("bags, and also a laptop?", llm=llm)).reply == SAID


@pytest.mark.parametrize(("reply", "claims"), [
    ("You can take 15 kilos.", True),
    ("Pets aren't allowed in the cabin.", True),
    ("There is no cancellation fee. Shall I go ahead?", True),
    ("Is your question about baggage?", False),
    ("Your flight leaves at 7 AM from gate 4.", False),
    ("Your refund of 5000 rupees is being processed.", False),
    ("Could you give me your booking reference?", False),
])
def test_what_counts_as_stating_a_policy(reply, claims) -> None:
    assert policy.states_a_rule(reply) is claims


async def test_after_escalation_the_model_is_not_asked(scripted) -> None:
    llm = scripted("I can move you to IX1265 at 12:15.")

    result = await run_turn("what other flights are there?", llm=llm,
                            flow_id="servicing", flow_state="escalated")

    assert llm.calls_seen == 0
    assert "colleague" in result.reply
    assert (result.flow_state, result.escalated) == ("escalated", False)


async def test_the_handover_is_announced_in_fixed_words(scripted, call) -> None:
    """Seen live: the model read `{"escalated": true, ...}` out to the customer."""
    llm = scripted([call("escalate_to_human", reason="asked")], '{"escalated": true}')

    result = await run_turn("yes please", llm=llm)

    assert "passing you to one of my colleagues" in result.reply
    assert result.escalated and llm.calls_seen == 1


def test_policy_search_is_offered_wherever_the_agent_still_acts() -> None:
    states = get_flow("servicing").states
    assert {n for n, s in states.items() if policy.TOOL not in s.tools} == {"escalated"}
