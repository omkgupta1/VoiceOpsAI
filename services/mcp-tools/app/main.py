"""
VoiceOps MCP tool server.

Serves the agent's nine tools over MCP (Streamable HTTP at /mcp), between the AI
service and the flight service:

    AI service (MCP client) ──/mcp──► this server ──HTTP──► flight service

**Private-network only.** It is never published to the internet; locally its
port binds to 127.0.0.1. On top of that, every request to /mcp needs the bearer
secret, Host must be one we expect, and any request with an Origin header is
refused (nothing legitimate calls this from a browser). Mutating tools also need
the gate's confirmation token — see `server.py`.

Stateless HTTP: each request stands alone, so a restart of this server costs the
AI service nothing more than the requests in flight at that moment.
"""

from __future__ import annotations

import hmac
from contextlib import asynccontextmanager

import voiceops_telemetry as telemetry
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings
from voiceops_telemetry import metrics

from app.config import settings

telemetry.setup("mcp-tools")
from app.server import mcp  # noqa: E402  (after setup, so httpx is instrumented)

if not settings.mcp_auth_token or not settings.tools_confirmation_secret:
    # Fail closed. A tool server that can cancel bookings must never start open.
    raise SystemExit(
        "MCP_AUTH_TOKEN and TOOLS_CONFIRMATION_SECRET must both be set "
        "(see .env.example) — refusing to start an unauthenticated tool server."
    )

_mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.allowed_hosts,
        allowed_origins=[],
    ),
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(
    title="VoiceOps MCP tools",
    description="The agent's tools over the Model Context Protocol. Internal only.",
    version="0.1.0",
    lifespan=lifespan,
)

telemetry.instrument_fastapi(app, exclude=("mcp",))
metrics.install(app)

_EXPECTED = f"Bearer {settings.mcp_auth_token}"


@app.middleware("http")
async def require_bearer(request: Request, call_next):
    """Every MCP request must carry the shared secret. Health and metrics stay open."""
    if request.url.path.startswith("/mcp"):
        supplied = request.headers.get("authorization", "")
        # Constant-time: the comparison must not leak how much of a guess was right.
        if not hmac.compare_digest(supplied.encode(), _EXPECTED.encode()):
            metrics.mcp_refused_total.labels("unauthorized").inc()
            return JSONResponse(
                status_code=401,
                content={"error": {"code": "UNAUTHORIZED", "message": "Missing or wrong token",
                                   "retryable": False}},
                headers={"WWW-Authenticate": "Bearer"},
            )
    return await call_next(request)


@app.get("/health", tags=["meta"])
async def health() -> dict:
    return {"service": "mcp-tools", "status": "ok", "tools": sorted(t.name for t in await mcp.list_tools())}


app.mount("/", _mcp_app)
