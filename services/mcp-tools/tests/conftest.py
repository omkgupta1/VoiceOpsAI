"""
Fixtures for the MCP tool server.

The flight service is mocked at the HTTP layer (httpx.MockTransport), and the MCP
client talks to the server in-process — the real protocol, no network.
"""

from __future__ import annotations

import json
import os

# No collector in unit tests: without this app.main's telemetry.setup() exports
# spans to localhost:4318 and fills the output with connection errors.
os.environ.setdefault("OTEL_SDK_DISABLED", "true")

import httpx
import pytest
from app import flight
from app.config import settings

SECRET = "unit-test-confirmation-secret"

# Set before anything imports app.main, which refuses to start without them.
settings.mcp_auth_token = "unit-test-bearer"
settings.tools_confirmation_secret = SECRET


class _Calls(list):
    """(method, path) per request, plus the customer scope each one carried."""

    def __init__(self) -> None:
        super().__init__()
        self.customers: list[str | None] = []


@pytest.fixture
def flight_service(monkeypatch):
    """Answer flight-service requests from a {(method, path): (status, body)} table."""
    calls = _Calls()

    def install(routes: dict[tuple[str, str], tuple[int, dict]]):
        def handler(request: httpx.Request) -> httpx.Response:
            key = (request.method, request.url.path)
            calls.append(key)
            calls.customers.append(request.headers.get("X-VoiceOps-Customer"))
            status, body = routes.get(key, (404, {"error": {"code": "NOT_FOUND",
                                                            "message": "no route",
                                                            "retryable": False}}))
            return httpx.Response(status, content=json.dumps(body),
                                  headers={"content-type": "application/json"})

        monkeypatch.setattr(flight, "_transport", httpx.MockTransport(handler))
        return calls

    return install
