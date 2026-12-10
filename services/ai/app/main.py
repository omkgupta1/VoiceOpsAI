"""
VoiceOps AI service.

Owns the voice pipeline: speech in, an LLM choosing and running backend tools,
speech out. Providers for each layer are selected by environment variable and
implement the protocols in `app/providers/base.py`, so swapping a local model for
a hosted one is configuration rather than code.

**This service is internal and unauthenticated.** It enforces the confirmation
gate (ADR 0004) but has no notion of who is calling, so anything that can reach
it can cancel bookings. It binds loopback only, and the Node platform API — which
does check a token — is the sole way in. It previously served a push-to-talk page
at `/`; that now lives in the dashboard, behind a login.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

import voiceops_telemetry as telemetry
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from voiceops_telemetry import metrics

# Before the app is built, so auto-instrumentation patches httpx and psycopg
# before anything imports a client from them. Patching after a module has already
# bound the unpatched symbol silently does nothing.
telemetry.setup("ai")

from app.api.routes import router
from app.config import settings
from app.core import persistence, queue
from app.flows.loader import load_flows
from app.providers.registry import active
from app.realtime import phone
from app.realtime import routes as realtime
from app.tools.base import registry
from app.tools.mcp import load_tools_at_startup


def _validate_flows() -> None:
    """
    Every tool a flow names must actually be registered.

    Checked at startup, because a typo would otherwise present as a state whose
    tools silently do not appear — the agent would simply refuse to do something
    the flow says it can, with nothing in the logs to explain why.
    """
    known = set(registry.tools)
    for flow in load_flows().values():
        for name, state in flow.states.items():
            unknown = [tool for tool in state.tools if tool not in known]
            if unknown:
                raise ValueError(
                    f"flow '{flow.id}' state '{name}' names unregistered "
                    f"tool(s): {', '.join(unknown)}"
                )


def _require_secrets() -> None:
    """Without these every tool call would be refused; say so at startup instead."""
    missing = [name for name, value in (
        ("MCP_AUTH_TOKEN", settings.mcp_auth_token),
        ("TOOLS_CONFIRMATION_SECRET", settings.tools_confirmation_secret),
    ) if not value]
    if missing:
        raise SystemExit(f"{', '.join(missing)} not set — see .env.example")


@asynccontextmanager
async def lifespan(app: FastAPI):
    _require_secrets()
    # The tools come from the mcp-tools service, so they exist only once it has
    # answered — and the flows can only be checked against them after that.
    await load_tools_at_startup()
    _validate_flows()
    await persistence.open_pool()
    await queue.open_client()
    await phone.start()
    yield
    await phone.shutdown()
    await realtime.shutdown()
    await queue.close_client()
    await persistence.close_pool()


app = FastAPI(
    title="VoiceOps AI service",
    description="STT, LLM tool orchestration and TTS for voice support.",
    version="0.1.0",
    lifespan=lifespan,
)

telemetry.instrument_fastapi(app)
metrics.install(app)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Same error envelope as the flight service, so callers parse one shape."""
    if isinstance(exc.detail, dict) and "code" in exc.detail:
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": f"HTTP_{exc.status_code}",
                "message": str(exc.detail),
                "retryable": exc.status_code >= 500 or exc.status_code == 429,
            }
        },
    )


@app.get("/health", tags=["meta"])
async def health() -> dict:
    try:
        await persistence.ping()
        database = "up"
    except Exception as exc:
        database = f"down: {exc}"

    return {
        "service": "ai",
        "status": "ok" if database == "up" else "degraded",
        "database": database,
        "providers": active(),
        "tools": sorted(registry.tools),
        "flows": {fid: sorted(flow.states) for fid, flow in load_flows().items()},
    }


app.include_router(router)
app.include_router(realtime.router)
app.include_router(phone.router)


if __name__ == "__main__":
    import uvicorn

    # Loopback only: this service has no authentication of its own.
    uvicorn.run(
        "app.main:app", host="127.0.0.1", port=settings.ai_port,
        log_level=settings.log_level, reload=True,
    )
