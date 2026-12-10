"""
Who a conversation is for: customers see and change only their own bookings.

The tool server and flight service enforce the booking side (tested there);
these are the AI service's part: trusting only the API's headers, keeping a
customer to their own calls, and minting tokens bound to them.
"""

from __future__ import annotations

import pytest
from app.config import settings
from app.core import caller as callers
from app.core import persistence
from app.core.caller import Caller
from app.orchestrator.turn import run_turn
from app.tools import confirmation
from fastapi import HTTPException

ME = "6f1c2d3e-0000-4000-8000-00000000abcd"
SOMEONE = "11111111-2222-4333-8444-555555555555"
USER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def test_a_customer_login_with_no_customer_is_refused() -> None:
    with pytest.raises(HTTPException) as refused:
        callers.from_headers(x_voiceops_user=USER, x_voiceops_role="USER",
                             x_voiceops_customer=None)
    assert refused.value.status_code == 403


def test_a_malformed_customer_id_is_refused() -> None:
    with pytest.raises(HTTPException) as refused:
        callers.from_headers(x_voiceops_user=USER, x_voiceops_role="USER",
                             x_voiceops_customer="not-a-uuid")
    assert refused.value.status_code == 400


def test_staff_are_unscoped() -> None:
    staff = callers.from_headers(x_voiceops_user=USER, x_voiceops_role="ADMIN",
                                 x_voiceops_customer=None)
    assert not staff.is_customer


@pytest.fixture
def calls(monkeypatch) -> dict[str, dict]:
    table = {"mine": {"customer_id": ME, "started_by": USER},
             "theirs": {"customer_id": SOMEONE, "started_by": None}}

    async def owner(call_id):
        return table.get(call_id)

    async def create(*, channel, customer_id=None, started_by=None):
        table["new"] = {"customer_id": customer_id, "started_by": started_by}
        return "new"

    monkeypatch.setattr(persistence, "call_owner", owner)
    monkeypatch.setattr(persistence, "create_call", create)
    return table


async def test_a_customer_continues_only_their_own_calls(calls) -> None:
    me = Caller(user=USER, role="USER", customer=ME)
    assert await callers.open_call(me, "mine", "browser") == ("mine", False)
    for other in ("theirs", "no-such-call"):
        with pytest.raises(HTTPException) as hidden:
            await callers.open_call(me, other, "browser")
        assert hidden.value.status_code == 404  # not "forbidden": ids can't be probed


async def test_staff_may_continue_any_call(calls) -> None:
    admin = Caller(user=USER, role="ADMIN")
    assert await callers.open_call(admin, "theirs", "browser") == ("theirs", False)


async def test_a_new_call_records_whose_it_is(calls) -> None:
    await callers.open_call(Caller(user=USER, role="USER", customer=ME), None, "browser")
    assert calls["new"] == {"customer_id": ME, "started_by": USER}


async def test_the_gate_mints_tokens_for_the_customer_in_the_conversation(
    scripted, call, tool_calls,
) -> None:
    callers.use(Caller(user=USER, role="USER", customer=ME))
    llm = scripted([call("cancel_booking", pnr="K4TQ2B")], "Cancelled.")
    await run_turn("yes, cancel it", llm=llm, informed_bookings={"K4TQ2B"})

    (name, _, token) = tool_calls[-1]
    assert name == "cancel_booking"
    secret = settings.tools_confirmation_secret
    assert confirmation.verify(secret, token, "cancel_booking", "K4TQ2B", customer=ME) is None
    assert confirmation.verify(secret, token, "cancel_booking", "K4TQ2B") is not None


async def test_a_brief_reaches_the_model_as_a_system_message(scripted) -> None:
    llm = scripted("Hello Ananya.")
    await run_turn("hi", llm=llm, brief="The caller is signed in as Ananya.")
    system = [m.content for m in llm.seen[0] if m.role == "system"]
    assert system[-1] == "The caller is signed in as Ananya."
