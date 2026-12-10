"""
Phone the agent over WebRTC, as a browser would, and check what happens.

    make test-realtime     (needs `make up` and `make ai`)

A scripted caller: each scenario is a timeline of phrases, spoken with Piper
into one continuous audio track, sent over a real WebRTC connection (aiortc)
to `/v1/realtime/offer`. What comes back over the data channel — what the agent
heard, what it did, whether it was interrupted — is checked against the
scenario. Nothing is changed: the barge-in scenario stops at the gate's refusal.

Like `test_voice_loop.py` this needs real models (Groq STT + LLM) and is not part
of CI; the rules underneath are unit-tested in `tests/test_realtime.py`.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import sys
import tempfile
import time
import wave

import httpx
import numpy as np
import psycopg
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaPlayer
from app.config import settings
from app.providers.registry import get_tts
from psycopg.rows import dict_row

OFFER_URL = f"http://localhost:{settings.ai_port}/v1/realtime/offer"
GREEN, RED, DIM, RESET = "\033[32m", "\033[31m", "\033[2m", "\033[0m"
RATE = 48_000


async def caller_track(plan: list[tuple[float, str]], seconds: float, path: str) -> None:
    """One WAV: silence, with each phrase spoken at its offset."""
    track = np.zeros(int(seconds * RATE), dtype=np.int16)
    tts = get_tts()
    for start, text in plan:
        audio = await tts.synthesize(text)
        with wave.open(io.BytesIO(audio.data)) as clip:
            source = np.frombuffer(clip.readframes(clip.getnframes()), dtype=np.int16)
            rate = clip.getframerate()
        resampled = np.interp(
            np.arange(0, len(source) * RATE / rate) * rate / RATE,
            np.arange(len(source)), source,
        ).astype(np.int16)
        at = int(start * RATE)
        track[at:at + len(resampled)] = resampled[: len(track) - at]
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(track.tobytes())


async def call(path: str, seconds: float) -> list[tuple[float, str, dict]]:
    """Play the track into a call; return every data-channel event with its time."""
    events: list[tuple[float, str, dict]] = []
    pc = RTCPeerConnection()
    channel = pc.createDataChannel("chat")
    started = time.perf_counter()

    @channel.on("open")
    def on_open() -> None:
        channel.send(json.dumps({"label": "rtvi-ai", "type": "client-ready", "id": "1",
                                 "data": {"version": "1.0.0"}}))

    @channel.on("message")
    def on_message(raw: str) -> None:
        try:
            message = json.loads(raw)
        except ValueError:
            return
        events.append((time.perf_counter() - started, message.get("type", ""),
                       message.get("data") or {}))

    player = MediaPlayer(path)
    pc.addTrack(player.audio)
    await pc.setLocalDescription(await pc.createOffer())
    async with httpx.AsyncClient(timeout=30) as http:
        answer = (await http.post(OFFER_URL, json={
            "sdp": pc.localDescription.sdp, "type": pc.localDescription.type,
        })).raise_for_status().json()
    await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
    await asyncio.sleep(seconds)
    await pc.close()
    return events


def turns(events) -> list[dict]:
    return [data for _, kind, data in events
            if kind == "server-message" and data.get("type") == "turn"]


def show(events) -> None:
    for at, kind, data in events:
        if kind == "user-transcription" and data.get("final", True):
            print(f"        {DIM}{at:5.1f}s heard{RESET}  {data.get('text')}")
        elif kind == "server-message" and data.get("type") == "turn":
            tools = [f"{t['name']}:{'ok' if t['ok'] else t['error_code']}"
                     for t in data["tool_calls"]]
            print(f"        {DIM}{at:5.1f}s agent{RESET}  {data['reply'][:90]}  {DIM}{tools}{RESET}")
        elif kind == "server-message" and data.get("type") == "readback_unheard":
            print(f"        {DIM}{at:5.1f}s readback interrupted{RESET}  {data['bookings']}")
        elif kind == "bot-started-speaking":
            print(f"        {DIM}{at:5.1f}s agent starts speaking{RESET}")


def clear_booking() -> str:
    """A confirmed, upcoming booking whose reference is letters Whisper hears reliably."""
    with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
        rows = conn.execute(
            """
            SELECT b.pnr FROM bookings b JOIN flights f ON f.id = b.flight_id
             WHERE b.status = 'CONFIRMED' AND f.scheduled_departure > now() + interval '2 hours'
             ORDER BY f.scheduled_departure
            """
        ).fetchall()
    for row in rows:
        # Letters only, and none Whisper confuses with digits or words (O/0, I/1, S/as).
        if re.fullmatch(r"[A-HJ-NP-RT-Z]{6}", row["pnr"].strip()):
            return row["pnr"].strip()
    raise SystemExit("no upcoming letters-only booking to test with — run `make db-reset`")


async def main() -> int:
    failures = 0
    scratch = tempfile.TemporaryDirectory(prefix="voiceops-realtime-")
    tmp = f"{scratch.name}/caller.wav"

    # ---- 1. A question, answered by voice ----
    print("\n  1. ask about a flight, hands-free")
    await caller_track([(7, "Is flight AI2555 delayed?")], 22, tmp)
    events = await call(tmp, 23)
    show(events)
    asked = [t for t in turns(events)
             if any(c["name"] == "check_flight_status" for c in t["tool_calls"])]
    if asked:
        print(f"     {GREEN}pass{RESET}  heard, looked up and answered")
    else:
        print(f"     {RED}fail{RESET}  no check_flight_status turn")
        failures += 1

    # ---- 2. Barge-in during a readback: the gate must not count it ----
    pnr = clear_booking()
    spelled = " ".join(pnr)
    print(f"\n  2. interrupt the readback of {pnr}, then say yes")
    await caller_track([(7, f"My booking reference is {spelled}."), (16, "Yes, cancel it.")],
                       30, tmp)
    events = await call(tmp, 31)
    show(events)
    unheard = any(kind == "server-message" and data.get("type") == "readback_unheard"
                  for _, kind, data in events)
    cancelled = any(c["name"] == "cancel_booking" and c["ok"]
                    for t in turns(events) for c in t["tool_calls"])
    if unheard and not cancelled:
        print(f"     {GREEN}pass{RESET}  interrupted readback not counted; nothing cancelled")
    else:
        print(f"     {RED}fail{RESET}  readback_unheard={unheard} cancelled={cancelled}")
        failures += 1

    print(f"\n  {GREEN if not failures else RED}{2 - failures}/2 real-time scenarios passed"
          f"{RESET}\n")
    scratch.cleanup()
    return failures


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
