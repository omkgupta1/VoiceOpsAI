"""
Confirmation tokens: the gate's approval, checkable by the tool server.

The confirmation gate lives in the AI service: a booking may only be changed
after its details were read back to the customer and they then agreed. Until
MCP, nothing else could call the tools, so the gate was enough. Now the tools
sit behind a network protocol, and anything that gets past the bearer secret
could call `cancel_booking` directly — so the mutating tools refuse to run
without a token only the gate can sign.

    v2.<expiry unix seconds>.<HMAC-SHA256(secret, "v2|<tool>|<PNR>|<customer>|<expiry>") hex>

Bound to the tool and the booking, and short-lived: a token for "cancel K4TQ2B"
cannot reschedule it, cannot cancel another booking, and is useless a minute
later. v2 (Dec 2026) adds the customer the conversation is scoped to (empty for
staff): a token minted for a logged-in customer's turn is no good without that
same scope, so it can't be replayed to act outside their own bookings. The signing key is separate from the bearer secret.

This module is a deliberate copy of `services/mcp-tools/app/confirmation.py`.
This side signs (the gate in `orchestrator/turn.py`), that side verifies. Both
test suites assert the same fixed token (TEST_VECTOR), so the two copies cannot
drift apart unnoticed. A shared package would be the alternative; for sixty
lines with a known-answer test on both ends, a copy is the smaller thing to own.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time

VERSION = "v2"
TTL_SEC = 60

# Known-answer test shared with the AI service's copy of this module.
TEST_VECTOR = {
    "secret": "test-secret",
    "tool": "cancel_booking",
    "pnr": "k4tq 2b",
    "customer": "6f1c2d3e-0000-4000-8000-00000000abcd",
    "expires": 1_800_000_000,
    "token": "v2.1800000000.76055e0d6f95c4c749c6b0c2ebffd6c077f981c439d6b59b12bb669e46fe5874",
}


def _canonical(pnr: str) -> str:
    """Upper-case alphanumerics only, so "k4tq 2b" and "K4TQ2B" sign the same."""
    return re.sub(r"[^A-Z0-9]", "", (pnr or "").upper())


def _signature(secret: str, tool: str, pnr: str, customer: str, expires: int) -> str:
    message = f"{VERSION}|{tool}|{_canonical(pnr)}|{(customer or '').lower()}|{expires}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def mint(secret: str, tool: str, pnr: str, *, customer: str = "",
         now: float | None = None, expires: int | None = None) -> str:
    expiry = expires if expires is not None else int((now or time.time()) + TTL_SEC)
    return f"{VERSION}.{expiry}.{_signature(secret, tool, pnr, customer, expiry)}"


def verify(secret: str, token: str | None, tool: str, pnr: str, *,
           customer: str = "", now: float | None = None) -> str | None:
    """None if the token authorises `tool` on `pnr` right now; otherwise why not."""
    if not secret:
        return "the server has no confirmation key configured"
    if not token:
        return "no confirmation token"
    try:
        version, expiry_text, signature = token.split(".")
        expiry = int(expiry_text)
    except ValueError:
        return "malformed confirmation token"
    if version != VERSION:
        return "unsupported confirmation token version"
    if (now or time.time()) > expiry:
        return "confirmation token expired"
    if not hmac.compare_digest(signature, _signature(secret, tool, pnr, customer, expiry)):
        return "confirmation token does not match this tool, booking and caller"
    return None
