"""
The agent's tools, as an MCP server.

Ten tools, each a thin wrapper over a handler in `flight.py` (or `policy.py`, for
questions about the airline's rules), described with the
exact text in `catalog.py`. Every result travels as structured content with
`isError` set on failure (see `results.py`).

Three protections here, on top of the HTTP layer in `main.py` (bearer secret,
Host and Origin checks):

  * Mutating tools carry MCP's `destructiveHint`, everything else `readOnlyHint`
    — for clients' benefit. The AI service does not rely on these.
  * Mutating tools refuse to run without a confirmation token signed by the AI
    service's gate (`confirmation.py`), passed in the request's `_meta`. So a
    caller that gets past the bearer secret still cannot change a booking the
    gate did not approve.
  * Booking tools act for whoever the AI service says the conversation belongs
    to (`_meta` key `voiceops/customer`, from the customer's login). Present,
    the flight service only finds that customer's bookings, and a mutating
    call's confirmation token must have been minted for that same customer.
  * Unknown arguments are rejected before any handler runs. Validation would
    otherwise silently drop them, and a tool being called with arguments it was
    never designed for is worth refusing loudly.
"""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.context import ServerRequestContext
from mcp.server.mcpserver import Context, MCPServer
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS, CallToolResult, ToolAnnotations
from pydantic import Field
from voiceops_telemetry import metrics

from app import flight, policy
from app.catalog import CATALOG
from app.config import settings
from app.confirmation import verify
from app.results import ToolResult

# Where a mutating call carries the gate's approval.
CONFIRMATION_META_KEY = "voiceops/confirmation"
# Which customer the conversation is for; absent for staff.
CUSTOMER_META_KEY = "voiceops/customer"


def _arg(tool: str, name: str) -> Any:
    return Field(description=CATALOG[tool]["arguments"][name])


class ArgumentGuard:
    """Refuse a tools/call whose arguments name anything the tool does not accept."""

    async def __call__(self, ctx: ServerRequestContext[Any, Any], call_next):
        if ctx.method == "tools/call" and ctx.params:
            name = ctx.params.get("name")
            arguments = ctx.params.get("arguments") or {}
            entry = CATALOG.get(name) if isinstance(name, str) else None
            if entry is not None and isinstance(arguments, dict):
                unexpected = set(arguments) - set(entry["arguments"])
                if unexpected:
                    metrics.mcp_refused_total.labels("invalid_arguments").inc()
                    raise MCPError(
                        INVALID_PARAMS,
                        f"{name} does not accept: {', '.join(sorted(unexpected))}",
                    )
        return await call_next(ctx)


mcp = MCPServer(
    "voiceops-tools",
    title="VoiceOps airline servicing tools",
    instructions=(
        "Flight status, booking servicing and live flight data for an airline's "
        "support agent. cancel_booking and reschedule_booking change real bookings "
        "and require a confirmation token from the agent's confirmation gate."
    ),
    version="0.1.0",
    middleware=[ArgumentGuard()],
)

_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
_LIVE_DATA = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)
_MUTATING = ToolAnnotations(read_only_hint=False, destructive_hint=True,
                            idempotent_hint=False, open_world_hint=False)


def _register(fn, annotations: ToolAnnotations) -> None:
    mcp.add_tool(fn, name=fn.__name__, description=CATALOG[fn.__name__]["description"],
                 annotations=annotations)


def _customer(ctx: Context) -> str | None:
    meta = ctx.request_context.meta
    value = meta.get(CUSTOMER_META_KEY) if meta else None
    return value if isinstance(value, str) and value else None


def _confirmed(ctx: Context, tool: str, pnr: str) -> ToolResult | None:
    """A failure to return in place of running `tool`, or None if the gate approved it."""
    meta = ctx.request_context.meta
    token = meta.get(CONFIRMATION_META_KEY) if meta else None
    reason = verify(settings.tools_confirmation_secret, token, tool, pnr,
                    customer=_customer(ctx) or "")
    if reason is None:
        return None
    metrics.mcp_refused_total.labels("confirmation_required").inc()
    return ToolResult.failure(
        "CONFIRMATION_REQUIRED",
        f"Nothing was changed: {reason}. This tool only runs with the confirmation "
        "gate's approval for this booking.",
    )


# ---------- Read-only ----------


async def check_flight_status(
    flight_number: Annotated[str, _arg("check_flight_status", "flight_number")],
) -> CallToolResult:
    return (await flight.check_flight_status(flight_number)).to_mcp()


async def get_booking(
    pnr: Annotated[str, _arg("get_booking", "pnr")], ctx: Context,
) -> CallToolResult:
    return (await flight.get_booking(pnr, _customer(ctx))).to_mcp()


async def get_reschedule_options(
    pnr: Annotated[str, _arg("get_reschedule_options", "pnr")], ctx: Context,
) -> CallToolResult:
    return (await flight.get_reschedule_options(pnr, _customer(ctx))).to_mcp()


async def check_refund_status(
    pnr: Annotated[str, _arg("check_refund_status", "pnr")], ctx: Context,
) -> CallToolResult:
    return (await flight.check_refund_status(pnr, _customer(ctx))).to_mcp()


async def escalate_to_human(
    reason: Annotated[str, _arg("escalate_to_human", "reason")],
) -> CallToolResult:
    return (await flight.escalate_to_human(reason)).to_mcp()


async def check_airport_weather(
    airport_code: Annotated[str, _arg("check_airport_weather", "airport_code")],
) -> CallToolResult:
    return (await flight.check_airport_weather(airport_code)).to_mcp()


async def check_aircraft_position(
    flight_number: Annotated[str, _arg("check_aircraft_position", "flight_number")],
) -> CallToolResult:
    return (await flight.check_aircraft_position(flight_number)).to_mcp()


async def search_policy(
    question: Annotated[str, _arg("search_policy", "question")],
) -> CallToolResult:
    return (await policy.search_policy(question)).to_mcp()


# ---------- Mutating: gated by a confirmation token ----------


async def cancel_booking(
    pnr: Annotated[str, _arg("cancel_booking", "pnr")], ctx: Context,
) -> CallToolResult:
    if (refused := _confirmed(ctx, "cancel_booking", pnr)) is not None:
        return refused.to_mcp()
    return (await flight.cancel_booking(pnr, _customer(ctx))).to_mcp()


async def reschedule_booking(
    pnr: Annotated[str, _arg("reschedule_booking", "pnr")],
    flight_number: Annotated[str, _arg("reschedule_booking", "flight_number")],
    ctx: Context,
) -> CallToolResult:
    if (refused := _confirmed(ctx, "reschedule_booking", pnr)) is not None:
        return refused.to_mcp()
    return (await flight.reschedule_booking(pnr, flight_number, _customer(ctx))).to_mcp()


for _fn in (check_flight_status, get_booking, get_reschedule_options, check_refund_status,
            escalate_to_human, search_policy):
    _register(_fn, _READ_ONLY)
for _fn in (check_airport_weather, check_aircraft_position):
    _register(_fn, _LIVE_DATA)
for _fn in (cancel_booking, reschedule_booking):
    _register(_fn, _MUTATING)
