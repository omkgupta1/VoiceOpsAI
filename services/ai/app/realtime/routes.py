"""
Signalling for real-time calls from the browser.

WebRTC needs one exchange to set up a call: the browser POSTs its SDP offer, we
answer, and the audio then flows peer to peer. Trickled ICE candidates arrive
by PATCH. The call itself runs in the background for as long as the peer
connection stays up.

Like every route on this service, these are reached only through the platform
API, which checks the caller's login and permission first.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pydantic import BaseModel

from app.realtime.pipeline import run_call

router = APIRouter(prefix="/v1/realtime", tags=["realtime"])

_handler = SmallWebRTCRequestHandler()
# Running calls, held so they are not garbage-collected mid-call.
_calls: set[asyncio.Task] = set()


class Offer(BaseModel):
    sdp: str
    type: str
    pc_id: str | None = None
    restart_pc: bool | None = None


class Candidate(BaseModel):
    candidate: str
    sdp_mid: str
    sdp_mline_index: int


class Candidates(BaseModel):
    pc_id: str
    candidates: list[Candidate]


async def _start_call(connection: SmallWebRTCConnection) -> None:
    transport = SmallWebRTCTransport(
        webrtc_connection=connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    task = asyncio.create_task(run_call(transport, channel="browser-realtime"))
    _calls.add(task)
    task.add_done_callback(_calls.discard)


@router.post("/offer")
async def offer(body: Offer) -> dict[str, Any]:
    """Answer a browser's WebRTC offer and start the call."""
    answer = await _handler.handle_web_request(
        SmallWebRTCRequest(sdp=body.sdp, type=body.type, pc_id=body.pc_id,
                           restart_pc=body.restart_pc),
        _start_call,
    )
    return answer or {}


@router.patch("/offer")
async def candidates(body: Candidates) -> dict[str, str]:
    await _handler.handle_patch_request(SmallWebRTCPatchRequest(
        pc_id=body.pc_id,
        candidates=[IceCandidate(candidate=c.candidate, sdp_mid=c.sdp_mid,
                                 sdp_mline_index=c.sdp_mline_index)
                    for c in body.candidates],
    ))
    return {"status": "ok"}


@router.get("/calls")
async def running() -> dict[str, int]:
    return {"active": len(_calls)}


async def shutdown() -> None:
    """Hang up every call when the service stops."""
    await _handler.close()
    for task in list(_calls):
        task.cancel()
