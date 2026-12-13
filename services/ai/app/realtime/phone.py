"""
Phone calls: the agent rings a verified number through Twilio.

How a call goes:

  1. The dashboard asks (through the platform API, which checks the login) for
     a call to a number. Only numbers in PHONE_ALLOWED_NUMBERS are rung.
  2. We ask Twilio to ring it. The TwiML we hand over says: once answered,
     stream the call's audio to wss://<tunnel>/v1/phone/stream, passing a
     one-time token.
  3. Twilio opens that WebSocket. We check the request is signed with our auth
     token, then that the token is one we issued for that very call SID. Then
     the ordinary real-time pipeline runs on it, at the phone's 8kHz.

The WebSocket has to be public (Twilio connects from the internet), and the rest
of this service must stay loopback-only: it has no authentication of its own.
So the stream is served by a separate tiny app on its own port, and the tunnel
points at that port. Nothing else is reachable through it.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import secrets
import socket
import time
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import quoteattr

import httpx
import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, WebSocket
from loguru import logger
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pydantic import BaseModel, Field
from voiceops_telemetry import metrics

from app.config import settings
from app.core import caller as callers
from app.core import focus, persistence
from app.realtime import twilio
from app.realtime.pipeline import run_call

CHANNEL = "phone"
STREAM_PATH = "/v1/phone/stream"
PHONE_RATE = 8000
# How long Twilio has to send the stream's "start" message once connected.
START_TIMEOUT_SEC = 10
# How often to ask Twilio how a ringing call is doing.
POLL_SEC = 2.0
# After answering, how long until our stream must start: a trial account plays
# a notice first and waits for a key press.
ANSWER_GRACE_SEC = 45
# Ended calls kept for the dashboard to read their outcome.
KEEP_ENDED = 50

_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def _normalise(number: str) -> str:
    return re.sub(r"[\s\-().]", "", number)


def _allowed() -> set[str]:
    return {_normalise(n) for n in settings.phone_allowed_numbers.split(",") if n.strip()}


def masked(number: str) -> str:
    """Enough to recognise your own number, not enough to be a phone number."""
    return f"{number[:3]}•••••{number[-4:]}"


def _error(status: int, code: str, message: str, retryable: bool = False) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, "retryable": retryable})


# ---------- Calls in flight ----------

@dataclass
class PhoneCall:
    call_id: str
    user: str
    number: str
    token: str
    caller: callers.Caller = callers.SYSTEM
    sid: str | None = None
    # dialling -> ringing -> in_call -> ended, or dialling/ringing -> ended.
    state: str = "dialling"
    outcome: str | None = None
    answered: bool = False
    started: float = field(default_factory=time.monotonic)
    # What the agent says first, when the call is about a booking.
    greeting: str | None = None

    @property
    def active(self) -> bool:
        return self.state != "ended"

    def view(self) -> dict[str, Any]:
        return {"call_id": self.call_id, "state": self.state, "outcome": self.outcome,
                "to": masked(self.number)}


_calls: dict[str, PhoneCall] = {}
_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _finish(call: PhoneCall, outcome: str, status: str) -> None:
    """Record how the call ended. Only the first outcome counts."""
    if call.state == "ended":
        return
    call.state, call.outcome = "ended", outcome
    await persistence.set_call_metadata(call.call_id, "phone",
                                        {"to": masked(call.number), "outcome": outcome})
    await persistence.end_call(call_id=call.call_id, status=status)
    logger.info(f"call {call.call_id}: phone {outcome}")
    ended = [c for c in _calls.values() if not c.active]
    for old in ended[:-KEEP_ENDED]:
        _calls.pop(old.call_id, None)


async def _watch_ringing(call: PhoneCall) -> None:
    """
    Follow the call until our audio stream starts, or find out why it didn't.

    Twilio would tell us through a status webhook, but that's one more public
    endpoint; asking every couple of seconds while it rings is enough. The ring
    timeout is enforced here too, not by Twilio's `Timeout`: trial accounts
    refuse calls that set it.
    """
    deadline = time.monotonic() + settings.phone_ring_timeout_sec
    status = "queued"
    while call.state in ("dialling", "ringing") and time.monotonic() < deadline:
        await asyncio.sleep(POLL_SEC)
        if call.state not in ("dialling", "ringing") or not call.sid:
            return
        try:
            status = await twilio.call_status(call.sid)
        except (twilio.TwilioError, httpx.HTTPError) as error:
            logger.warning(f"call {call.call_id}: status check failed: {error}")
            continue
        if status == "ringing":
            call.state = "ringing"
        elif status == "in-progress" and not call.answered:
            # Answered. On a trial a notice plays and the caller must press a
            # key before our stream starts, so give that its own time.
            call.answered = True
            deadline = time.monotonic() + ANSWER_GRACE_SEC
        elif status in ("busy", "no-answer", "canceled"):
            metrics.realtime_events_total.labels(CHANNEL, "unanswered").inc()
            await _finish(call, status, "ABANDONED")
        elif status in ("failed", "completed"):
            # Completed without our stream ever starting: answered, but the
            # audio never reached us (most likely the tunnel), or nobody
            # pressed a key after the trial notice.
            await _finish(call, "failed" if status == "failed" else "no_audio", "FAILED")

    if call.state in ("dialling", "ringing"):
        if call.sid:
            with contextlib.suppress(twilio.TwilioError, httpx.HTTPError):
                await twilio.hang_up(call.sid)
        if call.answered:
            await _finish(call, "no_audio", "FAILED")
        else:
            metrics.realtime_events_total.labels(CHANNEL, "unanswered").inc()
            await _finish(call, "no-answer", "ABANDONED")


async def _limit_length(call: PhoneCall) -> None:
    """Hang up at PHONE_MAX_CALL_SEC (Twilio's `TimeLimit` is refused on trials)."""
    await asyncio.sleep(settings.phone_max_call_sec)
    if call.active and call.sid:
        logger.info(f"call {call.call_id}: phone call reached its time limit")
        with contextlib.suppress(twilio.TwilioError, httpx.HTTPError):
            await twilio.hang_up(call.sid)


# ---------- Internal routes (loopback; through the platform API) ----------

router = APIRouter(prefix="/v1/phone", tags=["phone"])


class Dial(BaseModel):
    to: str
    # Start the call about one of the caller's bookings (app/core/focus.py).
    focus_pnr: str | None = Field(None, max_length=12)


async def public_url() -> str:
    """The tunnel's https:// URL: configured, or asked of cloudflared."""
    if settings.phone_public_url:
        return settings.phone_public_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.get(f"{settings.phone_tunnel_metrics_url}/quicktunnel")
            hostname = response.json().get("hostname")
    except (httpx.HTTPError, ValueError):
        hostname = None
    if not hostname:
        raise _error(503, "TUNNEL_DOWN",
                     "No public URL for Twilio to stream to. Run `make tunnel`.", True)
    return f"https://{hostname}"


def twiml(stream_url: str, token: str) -> str:
    return (
        "<Response><Connect>"
        f"<Stream url={quoteattr(stream_url)}>"
        f"<Parameter name=\"token\" value={quoteattr(token)}/>"
        "</Stream></Connect></Response>"
    )


@router.get("/status")
async def status() -> dict[str, Any]:
    """Whether phone calls can be made right now, and if not, why."""
    if not twilio.configured():
        # The public demo runs without Twilio (its trial can't place these
        # calls). The portals show the option as "coming soon" on this flag.
        return {"enabled": False, "coming_soon": True,
                "reason": "Twilio is not configured in .env"}
    if not _allowed():
        return {"enabled": False, "reason": "PHONE_ALLOWED_NUMBERS is empty"}
    try:
        await public_url()
    except HTTPException as error:
        return {"enabled": False, "reason": error.detail["message"]}
    return {"enabled": True, "numbers": sorted(masked(n) for n in _allowed()),
            "active": sum(c.active for c in _calls.values())}


@router.post("/calls")
async def dial(body: Dial, caller: callers.Caller = Depends(callers.from_headers)) -> dict[str, Any]:
    if not twilio.configured():
        raise _error(503, "PHONE_DISABLED", "Twilio is not configured")
    number = _normalise(body.to)
    if not _E164.match(number):
        raise _error(400, "INVALID_NUMBER", "Give the number as +<country code><number>")
    if number not in _allowed():
        raise _error(403, "NUMBER_NOT_ALLOWED",
                     "That number isn't in PHONE_ALLOWED_NUMBERS")
    if sum(c.active for c in _calls.values()) >= settings.phone_max_concurrent:
        raise _error(429, "PHONE_BUSY", "Too many phone calls in progress", True)

    stream_url = (await public_url()).replace("https://", "wss://", 1) + STREAM_PATH
    call_id = await persistence.create_call(channel=CHANNEL, customer_id=caller.customer,
                                            started_by=caller.user)
    call = PhoneCall(call_id=call_id, user=caller.user or "unknown", number=number,
                     token=secrets.token_urlsafe(24), caller=caller,
                     greeting=await focus.start(call_id, caller.customer, body.focus_pnr,
                                                spoken=True))
    _calls[call_id] = call
    try:
        call.sid = await twilio.create_call(
            to=number, twiml=twiml(stream_url, call.token),
        )
    except (twilio.TwilioError, httpx.HTTPError) as error:
        metrics.realtime_events_total.labels(CHANNEL, "dial_failed").inc()
        await _finish(call, "dial_failed", "FAILED")
        logger.warning(f"call {call_id}: dial failed: {error}")
        code = getattr(error, "code", None)
        if code == twilio.NOT_VERIFIED:
            raise _error(400, "NUMBER_NOT_VERIFIED", "Twilio trial accounts can only ring "
                         "verified numbers: add it under Verified Caller IDs") from error
        if code == twilio.NOT_PERMITTED:
            raise _error(400, "COUNTRY_NOT_ENABLED", "Enable calls to this country in "
                         "Twilio's Voice geo permissions") from error
        if "trial account" in str(error).lower():
            raise _error(402, "PHONE_NEEDS_UPGRADE", "Twilio trial accounts can't stream "
                         "call audio to an agent (<Stream> is blocked) or ring another "
                         "country. Upgrade the Twilio account to use phone calls.") from error
        if code == twilio.INVALID_NUMBER:
            raise _error(400, "INVALID_NUMBER", "Twilio says that isn't a valid number") from error
        raise _error(502, "PHONE_PROVIDER_ERROR", f"Twilio refused the call: {error}",
                     True) from error

    metrics.realtime_events_total.labels(CHANNEL, "dialled").inc()
    logger.info(f"call {call_id}: ringing {masked(number)} for {call.user}")
    _spawn(_watch_ringing(call))
    return call.view()


def _known(call_id: str) -> PhoneCall:
    call = _calls.get(call_id)
    if not call:
        raise _error(404, "CALL_NOT_FOUND", "No phone call with that id")
    return call


@router.get("/calls/{call_id}")
async def call_state(call_id: str) -> dict[str, Any]:
    return _known(call_id).view()


@router.post("/calls/{call_id}/hangup")
async def hang_up(call_id: str) -> dict[str, Any]:
    call = _known(call_id)
    if call.active and call.sid:
        try:
            await twilio.hang_up(call.sid)
        except (twilio.TwilioError, httpx.HTTPError) as error:
            raise _error(502, "PHONE_PROVIDER_ERROR", str(error), True) from error
        if call.state != "in_call":
            # Never answered: nothing else will record the end.
            await _finish(call, "canceled", "ABANDONED")
    return call.view()


# ---------- The public stream (the only thing the tunnel reaches) ----------

public_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


async def _start_message(websocket: WebSocket) -> dict[str, Any] | None:
    """Twilio sends `connected`, then `start` with the call's details."""
    async def read() -> dict[str, Any] | None:
        for _ in range(3):
            message = await websocket.receive_json()
            if message.get("event") == "start":
                return message.get("start") or {}
        return None
    try:
        return await asyncio.wait_for(read(), START_TIMEOUT_SEC)
    except (TimeoutError, ValueError, RuntimeError):
        return None


def _claim(start: dict[str, Any]) -> PhoneCall | None:
    """The call this stream is for, if it's one we placed and nobody has claimed."""
    token = (start.get("customParameters") or {}).get("token", "")
    for call in _calls.values():
        if (
            call.state in ("dialling", "ringing")
            and call.token and token
            and secrets.compare_digest(call.token, token)
            and call.sid == start.get("callSid")
            and start.get("accountSid") == settings.twilio_account_sid
        ):
            call.token = ""  # one stream per call
            return call
    return None


async def _reject(websocket: WebSocket, why: str) -> None:
    metrics.realtime_events_total.labels(CHANNEL, "stream_rejected").inc()
    logger.warning(f"phone stream rejected: {why}")
    await websocket.close(code=1008)


@public_app.websocket(STREAM_PATH)
async def stream(websocket: WebSocket) -> None:
    # Twilio signs the WebSocket request with our auth token, over the URL it
    # was told to connect to. Checked before accepting: nothing unsigned gets
    # as far as a pipeline.
    url = f"wss://{websocket.headers.get('host', '')}{STREAM_PATH}"
    if not twilio.signed_by_twilio(websocket.headers.get("x-twilio-signature"), url):
        await _reject(websocket, "bad or missing X-Twilio-Signature")
        return
    await websocket.accept()

    start = await _start_message(websocket)
    call = _claim(start) if start else None
    if not call:
        await _reject(websocket, "not a call we placed, or already streaming")
        return
    call.state = "in_call"
    limit = asyncio.create_task(_limit_length(call))

    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=TwilioFrameSerializer(
                stream_sid=start["streamSid"],
                call_sid=call.sid,
                account_sid=settings.twilio_account_sid,
                auth_token=settings.twilio_auth_token,
            ),
        ),
    )
    try:
        await run_call(transport, channel=CHANNEL, call_id=call.call_id, caller=call.caller,
                       greeting=call.greeting,
                       audio_in_sample_rate=PHONE_RATE, audio_out_sample_rate=PHONE_RATE)
    finally:
        limit.cancel()
        await _finish(call, "completed", "COMPLETED")


# ---------- Running the public app alongside the main one ----------

class _Server(uvicorn.Server):
    """A second server in this process: the main one owns the signal handlers."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


_server: _Server | None = None


async def start() -> None:
    """Serve the stream on its own loopback port, if Twilio is configured."""
    global _server
    if not twilio.configured():
        logger.info("phone calls off: Twilio is not configured")
        return
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", settings.phone_port))
    except OSError as error:
        sock.close()
        logger.error(f"phone calls off: port {settings.phone_port} unavailable: {error}")
        return
    _server = _Server(uvicorn.Config(
        public_app, log_level=settings.log_level, lifespan="off",
        # The tunnel is the only client; its headers aren't to be trusted for
        # anything, so don't rewrite the client address from them either.
        proxy_headers=False, timeout_graceful_shutdown=5,
    ))
    _spawn(_server.serve(sockets=[sock]))
    logger.info(f"phone stream listening on 127.0.0.1:{settings.phone_port}")


async def shutdown() -> None:
    """Hang up phone calls in flight, then stop the stream server."""
    for call in list(_calls.values()):
        if call.active and call.sid:
            with contextlib.suppress(twilio.TwilioError, httpx.HTTPError):
                await twilio.hang_up(call.sid)
    if _server:
        _server.should_exit = True
    for task in list(_tasks):
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(task, 5)
