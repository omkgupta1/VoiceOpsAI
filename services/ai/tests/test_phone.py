"""
Phone calls: who may be rung, and which audio streams are let in.

Twilio and Postgres are replaced; nothing here places a real call. The live
path (Twilio → tunnel → pipeline) is checked by hand: see INTERVIEW-PREP §26.
"""

from __future__ import annotations

import asyncio
from xml.etree import ElementTree

import pytest
from app.config import settings
from app.core.caller import Caller
from app.realtime import phone, twilio
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ME = "+919876543210"
SID = "AC" + "0" * 32


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(settings, "twilio_account_sid", SID)
    monkeypatch.setattr(settings, "twilio_auth_token", "test-auth-token")
    monkeypatch.setattr(settings, "twilio_from_number", "+15550001111")
    monkeypatch.setattr(settings, "phone_allowed_numbers", f"{ME}, +44 20 7946 0000")
    monkeypatch.setattr(settings, "phone_public_url", "https://example.trycloudflare.com")
    monkeypatch.setattr(phone, "POLL_SEC", 0)
    phone._calls.clear()
    yield
    phone._calls.clear()


class Twilio:
    """Stands in for Twilio's REST API and our database."""

    def __init__(self) -> None:
        self.placed: list[dict] = []
        self.statuses: list[str] = []
        self.hung_up: list[str] = []
        self.refuse: twilio.TwilioError | None = None
        self.ended: dict[str, str] = {}
        self.metadata: dict[str, dict] = {}
        self.spawned: list = []


@pytest.fixture
def world(monkeypatch) -> Twilio:
    w = Twilio()

    async def create_call(**kwargs):
        if w.refuse:
            raise w.refuse
        w.placed.append(kwargs)
        return f"CA{len(w.placed):032d}"

    async def call_status(sid):
        return w.statuses.pop(0) if w.statuses else "ringing"

    async def hang_up(sid):
        w.hung_up.append(sid)

    async def create(*, channel, customer_id=None, started_by=None):
        return f"call-{len(w.ended) + len(w.placed) + 1}"

    async def end_call(*, call_id, status):
        w.ended[call_id] = status

    async def set_meta(call_id, key, value):
        w.metadata[call_id] = value

    def spawn(coro):
        w.spawned.append(coro)
        coro.close()

    monkeypatch.setattr(twilio, "create_call", create_call)
    monkeypatch.setattr(twilio, "call_status", call_status)
    monkeypatch.setattr(twilio, "hang_up", hang_up)
    monkeypatch.setattr(phone.persistence, "create_call", create)
    monkeypatch.setattr(phone.persistence, "end_call", end_call)
    monkeypatch.setattr(phone.persistence, "set_call_metadata", set_meta)
    monkeypatch.setattr(phone, "_spawn", spawn)
    return w


async def _refused(to: str) -> str:
    with pytest.raises(HTTPException) as caught:
        await phone.dial(phone.Dial(to=to), caller=Caller(user="u1"))
    return caught.value.detail["code"]


# ---------- Who may be rung ----------

async def test_rings_an_allowed_number_and_streams_back_to_the_tunnel(world) -> None:
    placed = await phone.dial(phone.Dial(to="+91 98765-43210"), caller=Caller(user="u1"))

    assert placed["state"] == "dialling"
    assert placed["to"] == "+91•••••3210"
    (request,) = world.placed
    assert request["to"] == ME
    assert 'url="wss://example.trycloudflare.com/v1/phone/stream"' in request["twiml"]
    call = phone._calls[placed["call_id"]]
    assert call.token and f'value="{call.token}"' in request["twiml"]
    assert set(request) == {"to", "twiml"}  # trial accounts refuse anything optional
    assert len(world.spawned) == 1  # something watches it ring


async def test_refuses_a_number_that_is_not_allowed(world) -> None:
    assert await _refused("+919999999999") == "NUMBER_NOT_ALLOWED"
    assert world.placed == []


async def test_refuses_something_that_is_not_a_phone_number(world) -> None:
    assert await _refused("9876543210") == "INVALID_NUMBER"
    assert await _refused("+91 98765 4321<x>") == "INVALID_NUMBER"


async def test_refuses_when_too_many_calls_are_running(world, monkeypatch) -> None:
    monkeypatch.setattr(settings, "phone_max_concurrent", 1)
    await phone.dial(phone.Dial(to=ME), caller=Caller(user="u1"))
    assert await _refused(ME) == "PHONE_BUSY"


async def test_an_unverified_number_is_explained_and_the_call_closed(world) -> None:
    world.refuse = twilio.TwilioError(400, twilio.NOT_VERIFIED, "unverified")
    assert await _refused(ME) == "NUMBER_NOT_VERIFIED"
    (call,) = phone._calls.values()
    assert (call.state, call.outcome) == ("ended", "dial_failed")
    assert world.ended[call.call_id] == "FAILED"


async def test_a_trial_account_is_explained_not_just_echoed(world) -> None:
    world.refuse = twilio.TwilioError(400, None, "Invalid or disallowed parameters provided "
                                      "- trial accounts have limited parameter access")
    assert await _refused(ME) == "PHONE_NEEDS_UPGRADE"


async def test_refuses_to_dial_without_a_tunnel(world, monkeypatch) -> None:
    monkeypatch.setattr(settings, "phone_public_url", "")
    monkeypatch.setattr(settings, "phone_tunnel_metrics_url", "http://127.0.0.1:9")
    assert await _refused(ME) == "TUNNEL_DOWN"
    assert world.placed == []


# ---------- While it rings ----------

async def _ringing(world) -> phone.PhoneCall:
    placed = await phone.dial(phone.Dial(to=ME), caller=Caller(user="u1"))
    return phone._calls[placed["call_id"]]


async def test_an_unanswered_call_is_recorded_as_abandoned(world) -> None:
    call = await _ringing(world)
    world.statuses = ["ringing", "no-answer"]
    await phone._watch_ringing(call)
    assert (call.state, call.outcome) == ("ended", "no-answer")
    assert world.ended[call.call_id] == "ABANDONED"
    assert world.metadata[call.call_id] == {"to": "+91•••••3210", "outcome": "no-answer"}


async def test_answered_but_no_audio_is_a_failure_not_a_silent_hang(world) -> None:
    call = await _ringing(world)
    world.statuses = ["completed"]
    await phone._watch_ringing(call)
    assert (call.outcome, world.ended[call.call_id]) == ("no_audio", "FAILED")


async def test_stops_ringing_at_our_own_timeout(world, monkeypatch) -> None:
    monkeypatch.setattr(settings, "phone_ring_timeout_sec", 0)
    call = await _ringing(world)
    await phone._watch_ringing(call)
    assert world.hung_up == [call.sid]
    assert (call.outcome, world.ended[call.call_id]) == ("no-answer", "ABANDONED")


async def test_answered_but_the_stream_never_arrives_is_hung_up(world, monkeypatch) -> None:
    monkeypatch.setattr(phone, "ANSWER_GRACE_SEC", 0)
    call = await _ringing(world)
    world.statuses = ["in-progress"]
    await phone._watch_ringing(call)
    assert world.hung_up == [call.sid]
    assert (call.outcome, world.ended[call.call_id]) == ("no_audio", "FAILED")


async def test_answering_gives_time_for_the_trial_notice(world, monkeypatch) -> None:
    """Answered near the end of the ring timeout; the stream starts after it."""
    monkeypatch.setattr(settings, "phone_ring_timeout_sec", 0.01)
    call = await _ringing(world)
    replies = iter(["in-progress"])

    async def status(sid):
        reply = next(replies, None)
        if reply is None:  # the caller pressed a key: our stream claims the call
            call.state = "in_call"
            return "in-progress"
        await asyncio.sleep(0.02)  # past the ring timeout by the time we see it
        return reply

    monkeypatch.setattr(twilio, "call_status", status)
    await phone._watch_ringing(call)
    assert call.answered and call.state == "in_call"
    assert world.hung_up == []


async def test_a_call_is_hung_up_at_the_length_limit(world, monkeypatch) -> None:
    monkeypatch.setattr(settings, "phone_max_call_sec", 0)
    call = await _ringing(world)
    call.state = "in_call"
    await phone._limit_length(call)
    assert world.hung_up == [call.sid]


async def test_cancelling_before_an_answer_hangs_up_and_records_it(world) -> None:
    call = await _ringing(world)
    await phone.hang_up(call.call_id)
    assert world.hung_up == [call.sid]
    assert world.ended[call.call_id] == "ABANDONED"


# ---------- Which streams are let in ----------

def _start(call: phone.PhoneCall, **overrides) -> dict:
    start = {"streamSid": "MZ1", "callSid": call.sid, "accountSid": SID,
             "customParameters": {"token": call.token}}
    return start | overrides


async def test_a_stream_is_claimed_once_with_the_right_token_and_call(world) -> None:
    call = await _ringing(world)
    start = _start(call)
    assert phone._claim(start) is call
    assert phone._claim(start) is None  # the token is spent


async def test_a_stream_for_another_call_or_account_is_refused(world) -> None:
    call = await _ringing(world)
    assert phone._claim(_start(call, callSid="CA-someone-else")) is None
    assert phone._claim(_start(call, accountSid="AC-another")) is None
    assert phone._claim(_start(call, customParameters={"token": "guess"})) is None
    assert phone._claim(_start(call, customParameters={})) is None
    assert phone._claim(_start(call)) is call


def _connect(headers: dict | None = None):
    client = TestClient(phone.public_app)
    return client.websocket_connect(phone.STREAM_PATH, headers=headers or {})


def test_an_unsigned_stream_is_refused_before_it_is_accepted() -> None:
    with pytest.raises(WebSocketDisconnect) as closed, _connect():
        pass
    assert closed.value.code == 1008


def test_a_stream_signed_with_another_key_is_refused() -> None:
    url = f"wss://testserver{phone.STREAM_PATH}"
    forged = twilio.signature(url).replace("A", "B").replace("a", "b") or "x"
    with pytest.raises(WebSocketDisconnect), _connect({"x-twilio-signature": forged}):
        pass


def test_a_signed_stream_for_no_call_of_ours_is_closed() -> None:
    url = f"wss://testserver{phone.STREAM_PATH}"
    with _connect({"x-twilio-signature": twilio.signature(url)}) as ws:
        ws.send_json({"event": "connected"})
        ws.send_json({"event": "start", "start": {"streamSid": "MZ1", "callSid": "CA1",
                                                    "accountSid": SID,
                                                    "customParameters": {"token": "nope"}}})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1008


def test_nothing_else_is_served_on_the_public_port() -> None:
    client = TestClient(phone.public_app)
    for path in ("/", "/docs", "/openapi.json", "/health", "/v1/turn", "/v1/phone/calls"):
        assert client.get(path).status_code == 404


# ---------- Small pieces ----------

def test_twiml_escapes_what_it_is_given() -> None:
    url, token = 'wss://h/x?a=1&b="2"', "t<k>'"
    # Our own output, not untrusted input.
    stream = ElementTree.fromstring(phone.twiml(url, token)).find("Connect/Stream")  # noqa: S314
    assert stream.get("url") == url
    assert stream.find("Parameter").get("value") == token


def test_signature_covers_the_url_and_every_parameter() -> None:
    base = twilio.signature("https://h/a", {"b": "2", "a": "1"})
    assert base == twilio.signature("https://h/a", {"a": "1", "b": "2"})  # order-free
    assert base != twilio.signature("https://h/b", {"a": "1", "b": "2"})
    assert base != twilio.signature("https://h/a", {"a": "1", "b": "3"})
    assert not twilio.signed_by_twilio(None, "https://h/a")
    assert not twilio.signed_by_twilio("", "https://h/a")


def test_masking_keeps_only_the_country_code_and_last_digits() -> None:
    assert phone.masked(ME) == "+91•••••3210"
