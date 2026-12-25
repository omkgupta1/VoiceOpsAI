"""
The HTTP layer: who may reach /mcp at all.

These run against the real ASGI app with its lifespan, so the SDK's Host and
Origin checks are the shipped ones, not a re-implementation.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

_INIT = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
_HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


@pytest.fixture(scope="module")
def http():
    from app.main import app

    with TestClient(app, base_url="http://127.0.0.1:8003") as client:
        yield client


def test_health_needs_no_token(http) -> None:
    body = http.get("/health").json()
    assert body["status"] == "ok" and len(body["tools"]) == 10


@pytest.mark.parametrize("authorization", [None, "Bearer wrong", "unit-test-bearer", "Basic x"])
def test_mcp_without_the_right_bearer_is_401(http, authorization) -> None:
    headers = _HEADERS | ({"authorization": authorization} if authorization else {})
    response = http.post("/mcp", json=_INIT, headers=headers)
    assert response.status_code == 401


def test_an_unexpected_host_is_refused(http) -> None:
    # DNS rebinding: a hostile name that resolves to this machine.
    response = http.post("/mcp", json=_INIT, headers=_HEADERS | {
        "authorization": "Bearer unit-test-bearer", "host": "evil.example"})
    assert response.status_code == 421


def test_a_browser_origin_is_refused(http) -> None:
    response = http.post("/mcp", json=_INIT, headers=_HEADERS | {
        "authorization": "Bearer unit-test-bearer", "origin": "http://evil.example"})
    assert response.status_code == 403


def test_the_right_bearer_from_an_allowed_host_gets_through(http) -> None:
    response = http.post("/mcp", json=_INIT, headers=_HEADERS | {
        "authorization": "Bearer unit-test-bearer"})
    # Past the HTTP guards; whatever the protocol layer then answers, it is not
    # an auth or host refusal.
    assert response.status_code not in (401, 403, 421)
