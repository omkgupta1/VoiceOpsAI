#!/usr/bin/env python
"""
End-to-end voice loop check.

Synthesises a spoken question with Piper, posts the audio to /v1/turn/audio,
and asserts the agent heard it well enough to call the right tool successfully.

The point is the round trip, not the wording of the reply: this catches the
failure mode that text tests structurally cannot — speech recognition mangling
an identifier so a lookup that should succeed does not. `AI858` transcribing as
`AI 858` or `AIA-858` is exactly the bug this exists to find.

The flight and booking are read from the database at run time. They used to be
hard-coded (AI858, 7MGFXC), and the switch to real AirLabs flights deleted
those rows, so the test failed on lookups no matter how well it heard.

Requires: the AI service on :8000, the flight service on :8002, piper on PATH,
and at least one upcoming synced flight (`make sync-flights`).

    make test-voice
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx
import psycopg
from app.config import resolve_path, settings

GREEN, RED, DIM, RESET = "\033[32m", "\033[31m", "\033[2m", "\033[0m"

AI_URL = f"http://localhost:{settings.ai_port}/v1/turn/audio"

_LIVE = """
    SELECT f.flight_number, b.pnr
      FROM bookings b JOIN flights f ON f.id = b.flight_id
     WHERE b.status = 'CONFIRMED' AND f.scheduled_departure > now() + interval '1 hour'
     ORDER BY f.scheduled_departure
     LIMIT 2
"""


def cases() -> list[tuple[str, str]]:
    """(spoken phrase, tool that must be called and succeed), on data that exists now."""
    with psycopg.connect(settings.database_url) as conn:
        rows = conn.execute(_LIVE).fetchall()
    if len(rows) < 2:
        raise SystemExit("  no upcoming bookings — run `make sync-flights` first")
    (flight_a, pnr_a), (flight_b, _) = rows
    return [
        (f"Is flight {flight_a} delayed?", "check_flight_status"),
        (f"What is the status of flight {flight_b}?", "check_flight_status"),
        (f"I want to look up booking {pnr_a}", "get_booking"),
        # Spelled out, the way a caller reads a reference off a screen.
        (f"My booking reference is {' '.join(pnr_a)}", "get_booking"),
        ("Can you put me through to a human agent?", "escalate_to_human"),
    ]


def speak(text: str, target: Path) -> None:
    subprocess.run(
        [settings.piper_bin, "-m", str(resolve_path(settings.piper_voice)), "-f", str(target)],
        input=text.encode(), capture_output=True, check=True,
    )


async def main() -> int:
    print(f"\n  voice loop  {DIM}piper -> /v1/turn/audio -> {settings.stt_provider} stt -> "
          f"llm -> tools{RESET}\n")
    voice_cases = cases()

    passed = 0
    async with httpx.AsyncClient(timeout=180.0) as client:
        with tempfile.TemporaryDirectory(prefix="voiceops-loop-") as tmp:
            for phrase, expected in voice_cases:
                wav = Path(tmp) / "q.wav"
                speak(phrase, wav)

                response = await client.post(
                    AI_URL, files={"audio": ("q.wav", wav.read_bytes(), "audio/wav")}
                )
                if response.status_code != 200:
                    print(f"  {RED}fail{RESET}  {phrase}\n        HTTP {response.status_code}")
                    continue

                body = response.json()
                called = {c["name"] for c in body["tool_calls"] if c["ok"]}
                ok = expected in called
                passed += ok

                mark = f"{GREEN}pass{RESET}" if ok else f"{RED}fail{RESET}"
                timings = body["timings"]
                print(f"  {mark}  {phrase}")
                print(f"        {DIM}heard{RESET} {body['transcript']!r}")
                print(f"        {DIM}tools{RESET} {sorted(called) or '(none)'}  "
                      f"{DIM}stt{RESET} {timings['stt_ms']}ms "
                      f"{DIM}llm{RESET} {timings['llm_ms']}ms "
                      f"{DIM}tts{RESET} {timings['tts_ms']}ms")
                if not ok:
                    print(f"        {RED}expected {expected}{RESET}")
                print()

    total = len(voice_cases)
    colour = GREEN if passed == total else RED
    print(f"  {colour}{passed}/{total} voice turns resolved correctly{RESET}\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
