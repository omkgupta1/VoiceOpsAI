"""
Fixtures for the AI service tests.

The LLM is scripted, never real. The properties under test — that the gate
holds, that a flow narrows the tool set — must hold for *any* model output,
including a model that has been talked into ignoring its instructions. Testing
them against a cooperative model would prove nothing, and would make the suite
depend on a 5GB download and a GPU.
"""

from __future__ import annotations

import os

# No collector in unit tests; without this, spans are exported to localhost:4318.
os.environ.setdefault("OTEL_SDK_DISABLED", "true")

import pytest
from app.config import settings
from app.providers.base import LLMResponse, Message, ToolCall, ToolSpec
from app.tools.base import Tool, ToolResult, registry
from app.tools.mcp import MUTATING, READ_ONLY

# Kept if .env provides one: the integration tests sign tokens the real tool
# server must accept.
settings.tools_confirmation_secret = (
    settings.tools_confirmation_secret or "unit-test-confirmation-secret"
)

# The real tools live in the mcp-tools service (and are tested there). Here they
# are stubs with the same names and arguments, so the gate and the flows are
# tested against *any* tool behaviour, with no network. Every tool succeeds
# unless a test says otherwise through the `tool_results` fixture.
STUB_ARGUMENTS = {
    "check_flight_status": ["flight_number"],
    "get_booking": ["pnr"],
    "cancel_booking": ["pnr"],
    "get_reschedule_options": ["pnr"],
    "reschedule_booking": ["pnr", "flight_number"],
    "check_refund_status": ["pnr"],
    "escalate_to_human": ["reason"],
    "check_airport_weather": ["airport_code"],
    "check_aircraft_position": ["flight_number"],
    "search_policy": ["question"],
}
assert set(STUB_ARGUMENTS) == READ_ONLY | MUTATING

# Every call the stubs received: (tool, arguments, confirmation token).
STUB_CALLS: list[tuple[str, dict, str | None]] = []
# A test may set a tool's result here; cleared after every test.
STUB_OVERRIDES: dict[str, ToolResult] = {}


def _stub(name: str):
    async def handle(arguments: dict, confirmation: str | None) -> ToolResult:
        STUB_CALLS.append((name, dict(arguments), confirmation))
        if name in STUB_OVERRIDES:
            return STUB_OVERRIDES[name]
        return ToolResult.success({"stub": name, **arguments})
    return handle


def install_stub_tools() -> None:
    registry.clear()
    for name, arguments in STUB_ARGUMENTS.items():
        registry.register(Tool(
            name=name,
            description=f"Stub of {name} for unit tests.",
            parameters={
                "type": "object",
                "properties": {arg: {"type": "string"} for arg in arguments},
                "required": arguments,
            },
            handler=_stub(name),
            mutating=name in MUTATING,
        ))


install_stub_tools()


@pytest.fixture(autouse=True)
def _fresh_stubs():
    install_stub_tools()
    STUB_CALLS.clear()
    STUB_OVERRIDES.clear()
    yield
    STUB_OVERRIDES.clear()


@pytest.fixture
def tool_calls() -> list[tuple[str, dict, str | None]]:
    """What the stub tools were called with, including the confirmation token."""
    return STUB_CALLS


@pytest.fixture
def tool_results() -> dict[str, ToolResult]:
    """Set `tool_results["get_booking"] = ToolResult.failure(...)` to make a tool fail."""
    return STUB_OVERRIDES


class ScriptedLLM:
    """An LLM that returns exactly what the test tells it to, in order."""

    name, model = "scripted", "scripted"

    def __init__(self, *turns: list[ToolCall] | str) -> None:
        self.turns = list(turns)
        self.seen: list[list[Message]] = []
        self.calls_seen = 0
        self.tools_offered: list[list[str]] = []

    async def complete(
        self, messages: list[Message], tools: list[ToolSpec] | None = None
    ) -> LLMResponse:
        self.calls_seen += 1
        self.seen.append(list(messages))
        # Recorded so a test can assert on what the flow actually offered,
        # rather than inferring it from what the model then did.
        self.tools_offered.append([t.name for t in tools] if tools else [])

        step = self.turns.pop(0) if self.turns else "Done."
        if isinstance(step, str):
            return LLMResponse(content=step, tool_calls=[], provider=self.name,
                               model=self.model, duration_ms=0)
        return LLMResponse(content=None, tool_calls=step, provider=self.name,
                           model=self.model, duration_ms=0)


@pytest.fixture
def scripted():
    return ScriptedLLM


@pytest.fixture
def call():
    def make(name: str, **arguments) -> ToolCall:
        return ToolCall(id=f"c{abs(hash(name)) % 9999}", name=name, arguments=arguments)
    return make


@pytest.fixture
def blocked():
    """Tool calls the confirmation gate stopped."""
    def pick(result) -> list[str]:
        return [i.name for i in result.tool_invocations
                if i.error_code == "CONFIRMATION_REQUIRED"]
    return pick


@pytest.fixture
def executed():
    """Tool calls that actually ran, whether or not they succeeded."""
    def pick(result) -> list[str]:
        return [i.name for i in result.tool_invocations
                if i.error_code != "CONFIRMATION_REQUIRED"]
    return pick
