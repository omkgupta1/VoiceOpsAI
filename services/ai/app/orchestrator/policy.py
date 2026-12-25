"""
Keeping policy answers to what the policies say.

`search_policy` (in mcp-tools) returns an answer already checked against the
sections it cites. This file is the other half: making sure that answer is what
the customer hears, and that the model doesn't skip the search.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from app.providers.base import Message, ToolCall
from app.tools.base import ToolResult

TOOL = "search_policy"

UNAVAILABLE = (
    "I can't check our policies right now, so I don't want to guess. "
    "Would you like me to put you through to a person?"
)

# Subjects that only the policies can answer. Bookings, flights, refunds in
# progress and weather are left out on purpose: those come from other tools.
_SUBJECT = re.compile(
    r"\b(baggage|luggage|carry-?on|cabin bags?|hand bag|kilos?|kilograms?|kgs?|"
    r"check-?in (?:opens|closes|counter)|online check-?in|power banks?|"
    r"photo id|pets?|infants?|unaccompanied|wheelchairs?|pregnan\w+|"
    r"(?:change|cancellation|rescheduling|excess|correction) (?:fees?|charges?)|"
    r"name (?:change|correction)s?|compensation|no-show|"
    r"(?:our|airline|refund|cancellation|baggage) polic(?:y|ies))\b",
    re.IGNORECASE,
)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def states_a_rule(reply: str) -> bool:
    """
    Does this reply tell the customer a policy?

    A reply that only asks something back ("which flight is your baggage on?")
    is not a claim, so sentences ending in a question mark are ignored. Errs
    towards searching: the cost of a needless search is a second, and of a made-up
    rule is a customer who relies on it.
    """
    return any(_SUBJECT.search(s) for s in _sentences(reply) if not s.endswith("?"))


# Signs that a message asks for more than the policy: a joining word, a second
# question, or a flight number. Wrong guesses cost one model call, not an answer.
_MORE = re.compile(r"\w.*\b(?:and|also|plus|as well|then)\b|\?.*\w|\b[A-Z0-9]{2} ?\d{2,4}\b",
                   re.IGNORECASE | re.DOTALL)


def may_ask_more(user_message: str) -> bool:
    return bool(_MORE.search(user_message))


def told(result: ToolResult) -> str:
    """What the model sees as the search's result: that it is dealt with, not the rules."""
    return (
        f'ANSWERED: the customer is being told this, word for word: "{reply(result)}" '
        "Do not repeat, rephrase or add to it. If they also asked for something else, "
        "deal with that now and reply about that only. If not, reply OK."
    )


def compose(policy_replies: list[str], rest: str | None) -> str:
    """
    The checked answers first, then whatever else the model had to say.

    First, because the rest may end in a question ("shall I cancel it?") that has
    to be the last thing the customer hears; the offer of a person moves to the
    end, or gives way to that question. Any policy the model restates anyway is
    cut from its part.
    """
    checked = " ".join(dict.fromkeys(policy_replies))
    kept = [s for s in _sentences(rest or "") if not states_a_rule(s) and s not in checked]
    if not kept:
        return checked
    said = [s for s in _sentences(checked) if not s.endswith("?")]
    offer = [s for s in _sentences(checked) if s.endswith("?")][:1]
    return " ".join([*said, *kept, *([] if kept[-1].endswith("?") else offer)])


def forced_search(user_message: str, history: list[Message]) -> ToolCall:
    """The search the model should have made. A follow-up needs the question before it."""
    before = next((m.content for m in reversed(history) if m.role == "user" and m.content), "")
    return ToolCall(id=f"policy_{uuid.uuid4().hex[:8]}", name=TOOL,
                    arguments={"question": f"{before} {user_message}".strip()})


def reply(result: ToolResult) -> str:
    """What to say, word for word."""
    said = (result.data or {}).get("answer") if result.ok else None
    return said if isinstance(said, str) and said.strip() else UNAVAILABLE


def outcome(result: ToolResult) -> str:
    return str((result.data or {}).get("outcome") or "answered") if result.ok else "unavailable"


def citations(tool: str, result: ToolResult) -> list[dict[str, Any]]:
    if tool != TOOL or not result.ok:
        return []
    return list((result.data or {}).get("citations") or [])
