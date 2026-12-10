"""
The little of Twilio's REST API phone calls need, and its request signatures.

Plain httpx rather than the Twilio SDK: three requests don't justify a
dependency, and httpx calls are already traced.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings

API = "https://api.twilio.com/2010-04-01"
TIMEOUT = httpx.Timeout(15.0)

# Twilio error codes we turn into an explanation the operator can act on.
# https://www.twilio.com/docs/api/errors
NOT_VERIFIED = 21219  # trial accounts may only call verified numbers
NOT_PERMITTED = 21215  # the account's geo permissions don't allow this country
INVALID_NUMBER = 21211


@dataclass
class TwilioError(Exception):
    status: int
    code: int | None
    message: str

    def __str__(self) -> str:
        return f"Twilio {self.status} ({self.code}): {self.message}"


def configured() -> bool:
    return bool(settings.twilio_account_sid and settings.twilio_auth_token
                and settings.twilio_from_number)


def _calls_url(call_sid: str | None = None) -> str:
    base = f"{API}/Accounts/{settings.twilio_account_sid}/Calls"
    return f"{base}/{call_sid}.json" if call_sid else f"{base}.json"


async def _request(method: str, url: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.request(
            method, url, data=data,
            auth=(settings.twilio_account_sid, settings.twilio_auth_token),
        )
    body = response.json() if response.content else {}
    if response.status_code >= 400:
        raise TwilioError(response.status_code, body.get("code"),
                          body.get("message", response.text[:200]))
    return body


async def create_call(*, to: str, twiml: str) -> str:
    """
    Ring `to` and run `twiml` once answered. Returns the call SID.

    Only the required parameters: trial accounts refuse calls that set optional
    ones such as `Timeout` or `TimeLimit` ("trial accounts have limited
    parameter access"), so the ring timeout and call length are enforced by us.
    """
    body = await _request("POST", _calls_url(), {
        "To": to,
        "From": settings.twilio_from_number,
        "Twiml": twiml,
    })
    return body["sid"]


async def call_status(call_sid: str) -> str:
    """queued, ringing, in-progress, completed, busy, no-answer, failed or canceled."""
    return (await _request("GET", _calls_url(call_sid)))["status"]


async def hang_up(call_sid: str) -> None:
    try:
        await _request("POST", _calls_url(call_sid), {"Status": "completed"})
    except TwilioError as error:
        if error.status != 404:  # already over
            raise


def signature(url: str, params: dict[str, str] | None = None) -> str:
    """
    What Twilio puts in `X-Twilio-Signature` for a request to `url`.

    HMAC-SHA1 over the full URL, then each POST parameter's name and value in
    name order, keyed with the account's auth token.
    https://www.twilio.com/docs/usage/security#validating-requests
    """
    payload = url + "".join(f"{key}{value}" for key, value in sorted((params or {}).items()))
    digest = hmac.new(settings.twilio_auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def signed_by_twilio(given: str | None, url: str) -> bool:
    return bool(given) and hmac.compare_digest(given, signature(url))
