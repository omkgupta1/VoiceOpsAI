"""
Who a conversation is for.

The platform API checks the login and tells this service who is talking, in
headers it sets itself (the browser can't: it never reaches this service):

  x-voiceops-user      the login's user id
  x-voiceops-role      USER (a customer), SUPERVISOR or ADMIN
  x-voiceops-customer  the customer that login belongs to (customers only)

A customer's conversation is *scoped*: the tools only find that customer's
bookings (enforced by the flight service, see the tool server), confirmation
tokens are minted for them, and they can only continue their own calls. Staff
conversations are unscoped: a supervisor can look up anyone's booking.

The scope lives in a context variable so the tool client can read it without
threading it through the orchestrator, the registry and every handler. Each
request, and each real-time turn, sets it for itself.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import Header, HTTPException


@dataclass(frozen=True)
class Caller:
    user: str | None = None
    role: str | None = None
    customer: str | None = None

    @property
    def is_customer(self) -> bool:
        return self.customer is not None


SYSTEM = Caller()

_current: ContextVar[Caller] = ContextVar("voiceops_caller", default=SYSTEM)


def current() -> Caller:
    return _current.get()


def use(caller: Caller) -> None:
    """Scope everything that follows in this request or task to `caller`."""
    _current.set(caller)


def _uuid(value: str | None, name: str) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(400, {"code": "INVALID_CALLER", "retryable": False,
                                  "message": f"{name} is not a valid id"}) from None


def from_headers(
    x_voiceops_user: str | None = Header(None),
    x_voiceops_role: str | None = Header(None),
    x_voiceops_customer: str | None = Header(None),
) -> Caller:
    """FastAPI dependency: the caller the API vouched for."""
    customer = _uuid(x_voiceops_customer, "x-voiceops-customer")
    if x_voiceops_role == "USER" and customer is None:
        # A customer login with no customer behind it must not fall through to
        # an unscoped (staff) conversation.
        raise HTTPException(403, {"code": "NO_CUSTOMER", "retryable": False,
                                  "message": "This login isn't linked to a customer"})
    return Caller(user=_uuid(x_voiceops_user, "x-voiceops-user"),
                  role=x_voiceops_role, customer=customer)


async def open_call(caller: Caller, call_id: str | None, channel: str) -> tuple[str, bool]:
    """
    The call to continue, or a new one. Returns (call_id, is_new).

    A customer may only continue a call that is theirs. Anyone else's is "not
    found", so ids can't be probed.
    """
    from app.core import persistence  # avoid an import cycle at module load

    if call_id:
        owner = await persistence.call_owner(call_id)
        if owner is None or (caller.is_customer and owner["customer_id"] != caller.customer):
            raise HTTPException(404, {"code": "CALL_NOT_FOUND", "retryable": False,
                                      "message": "No such call"})
        return call_id, False
    return await persistence.create_call(channel=channel, customer_id=caller.customer,
                                         started_by=caller.user), True
