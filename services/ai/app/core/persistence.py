"""
Persisting calls and conversation turns.

Every turn is written to PostgreSQL as it happens, rather than at the end of the
call. A call that crashes mid-way is exactly the one worth being able to inspect
afterwards, and an in-memory buffer would lose precisely that.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Json
from psycopg_pool import AsyncConnectionPool

from app.config import settings

_pool: AsyncConnectionPool | None = None


async def open_pool() -> None:
    global _pool
    _pool = AsyncConnectionPool(
        settings.database_url, min_size=1, max_size=10,
        kwargs={"row_factory": dict_row}, open=False,
    )
    await _pool.open(wait=True, timeout=10)


async def close_pool() -> None:
    if _pool is not None:
        await _pool.close()


@asynccontextmanager
async def _connection():
    if _pool is None:
        raise RuntimeError("Connection pool is not open")
    async with _pool.connection() as conn:
        yield conn


async def ping() -> bool:
    async with _connection() as conn:
        await conn.execute("SELECT 1")
    return True


async def create_call(*, channel: str = "browser", customer_id: str | None = None,
                      started_by: str | None = None) -> str:
    async with _connection() as conn:
        row = await (
            await conn.execute(
                """
                INSERT INTO calls (customer_id, status, channel, started_by)
                VALUES (%s, 'IN_PROGRESS', %s, %s)
                RETURNING id
                """,
                (customer_id, channel, started_by),
            )
        ).fetchone()
    return str(row["id"])


async def call_owner(call_id: str) -> dict[str, str | None] | None:
    """Whose call this is, or None if there's no such call (or a malformed id)."""
    try:
        async with _connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT customer_id::text, started_by::text FROM calls WHERE id = %s",
                    (call_id,),
                )
            ).fetchone()
    except Exception:  # an id that isn't a uuid at all: same answer as unknown
        return None
    return dict(row) if row else None


async def customer_brief(customer_id: str) -> str | None:
    """
    What a support agent would have on screen when a known customer calls.

    Their name, and their recent and upcoming bookings, so "cancel my Mumbai
    flight" works without reading a booking reference aloud. Only references
    and outlines: details still come from `get_booking`, which is also what the
    confirmation gate watches for before anything can be changed.
    """
    async with _connection() as conn:
        person = await (
            await conn.execute("SELECT full_name, tier FROM customers WHERE id = %s",
                               (customer_id,))
        ).fetchone()
        if not person:
            return None
        rows = await (
            await conn.execute(
                """
                SELECT b.pnr, b.status, f.flight_number, f.origin, f.destination,
                       to_char(f.scheduled_departure AT TIME ZONE 'Asia/Kolkata',
                               'DD Mon HH24:MI') AS departs
                  FROM bookings b JOIN flights f ON f.id = b.flight_id
                 WHERE b.customer_id = %s
                 ORDER BY (b.status = 'CONFIRMED') DESC, f.scheduled_departure DESC
                 LIMIT 12
                """,
                (customer_id,),
            )
        ).fetchall()
    trips = "; ".join(
        f"{r['pnr']}: {r['flight_number']} {r['origin']}→{r['destination']}, "
        f"{r['departs']} IST, {r['status']}"
        for r in rows
    ) or "none"
    return (
        f"The caller is signed in as {person['full_name']} ({person['tier']} member); "
        "their identity is already verified, so don't ask for it. Their bookings: "
        f"{trips}. You can only see and change this customer's own bookings: if they give "
        "a reference that isn't listed, look it up anyway, and if it isn't found, tell "
        "them it isn't on their account. That is not a reason to escalate."
    )


async def open_ticket(*, call_id: str, customer_id: str | None, reason: str | None) -> None:
    """Put an escalated call in the supervisors' queue, once per call."""
    async with _connection() as conn:
        await conn.execute(
            """
            INSERT INTO support_tickets (reference, call_id, customer_id, subject, priority)
            SELECT 'TK' || lpad((floor(random() * 1000000))::int::text, 6, '0'), %s, %s, %s,
                   CASE WHEN c.tier = 'PLATINUM' THEN 'HIGH' ELSE 'MEDIUM' END
              FROM (SELECT 1) AS one
              LEFT JOIN customers c ON c.id = %s
             WHERE NOT EXISTS (SELECT 1 FROM support_tickets WHERE call_id = %s)
            """,
            (call_id, customer_id, (reason or "Customer asked for a person")[:200],
             customer_id, call_id),
        )


async def audit(*, action: str, target_type: str, target_id: str, details: dict[str, Any],
                actor_id: str | None, actor_role: str | None, source: str = "voice") -> None:
    """One line in the admin's audit log."""
    async with _connection() as conn:
        await conn.execute(
            """
            INSERT INTO audit_log (actor_id, actor_email, actor_role, action,
                                   target_type, target_id, details, source)
            VALUES (%s, (SELECT email FROM users WHERE id = %s), %s, %s, %s, %s, %s, %s)
            """,
            (actor_id, actor_id, actor_role, action, target_type, target_id,
             Json(details), source),
        )


async def next_turn_index(call_id: str) -> int:
    async with _connection() as conn:
        row = await (
            await conn.execute(
                "SELECT coalesce(max(turn_index) + 1, 0) AS next FROM conversations WHERE call_id = %s",
                (call_id,),
            )
        ).fetchone()
    return int(row["next"])


async def record_turn(
    *,
    call_id: str,
    turn_index: int,
    speaker: str,
    message: str,
    intent: str | None = None,
    confidence: float | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    stt_ms: int | None = None,
    llm_ms: int | None = None,
    tts_ms: int | None = None,
    providers: dict[str, str] | None = None,
) -> None:
    async with _connection() as conn:
        await conn.execute(
            """
            INSERT INTO conversations (call_id, turn_index, speaker, message, intent,
                                       confidence, tool_calls, stt_ms, llm_ms, tts_ms, providers)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                call_id, turn_index, speaker, message, intent, confidence,
                Json(tool_calls or []), stt_ms, llm_ms, tts_ms, Json(providers or {}),
            ),
        )


async def update_call(
    *,
    call_id: str,
    intent: str | None = None,
    escalated: bool = False,
    escalation_reason: str | None = None,
) -> None:
    """
    Roll a completed turn up onto the call.

    `primary_intent` uses COALESCE so the first identified intent sticks: a call
    that starts as a cancellation and ends with an escalation is still, for
    reporting purposes, a cancellation call.
    """
    async with _connection() as conn:
        await conn.execute(
            """
            UPDATE calls
               SET primary_intent    = coalesce(primary_intent, %s),
                   status            = CASE WHEN %s THEN 'ESCALATED'::call_status ELSE status END,
                   escalation_status = CASE WHEN %s THEN 'ESCALATED'::escalation_status
                                            ELSE escalation_status END,
                   escalation_reason = coalesce(escalation_reason, %s)
             WHERE id = %s
            """,
            (intent, escalated, escalated, escalation_reason, call_id),
        )


async def end_call(*, call_id: str, status: str = "COMPLETED") -> None:
    async with _connection() as conn:
        await conn.execute(
            """
            UPDATE calls
               SET ended_at = now(),
                   status = CASE WHEN status = 'ESCALATED' THEN status ELSE %s::call_status END
             WHERE id = %s AND ended_at IS NULL
            """,
            (status, call_id),
        )


async def get_informed_bookings(call_id: str) -> set[str]:
    """
    Booking references whose details have been read back to the customer on this call.

    Kept on the call row rather than in process memory so the confirmation gate
    survives a restart. A gate that forgets on deploy is a gate that eventually
    cancels someone's booking without asking.
    """
    async with _connection() as conn:
        row = await (
            await conn.execute(
                "SELECT metadata -> 'informed_bookings' AS informed FROM calls WHERE id = %s",
                (call_id,),
            )
        ).fetchone()
    return set((row or {}).get("informed") or [])


async def set_informed_bookings(call_id: str, informed: set[str]) -> None:
    async with _connection() as conn:
        await conn.execute(
            """
            UPDATE calls
               SET metadata = jsonb_set(coalesce(metadata, '{}'::jsonb),
                                        '{informed_bookings}', %s::jsonb, true)
             WHERE id = %s
            """,
            (Json(sorted(informed)), call_id),
        )


async def set_call_metadata(call_id: str, key: str, value: Any) -> None:
    """Set one key of the call's metadata (e.g. how a phone call went)."""
    async with _connection() as conn:
        await conn.execute(
            """
            UPDATE calls
               SET metadata = jsonb_set(coalesce(metadata, '{}'::jsonb), %s, %s::jsonb, true)
             WHERE id = %s
            """,
            ([key], Json(value), call_id),
        )


async def get_flow_position(call_id: str) -> tuple[str | None, str | None]:
    """Which flow this call is in, and where in it. Stored on the call row."""
    async with _connection() as conn:
        row = await (
            await conn.execute(
                "SELECT flow_id, metadata ->> 'flow_state' AS flow_state FROM calls WHERE id = %s",
                (call_id,),
            )
        ).fetchone()
    return ((row or {}).get("flow_id"), (row or {}).get("flow_state"))


async def set_flow_position(call_id: str, flow_id: str, flow_state: str) -> None:
    async with _connection() as conn:
        await conn.execute(
            """
            UPDATE calls
               SET flow_id  = %s,
                   metadata = jsonb_set(coalesce(metadata, '{}'::jsonb),
                                        '{flow_state}', to_jsonb(%s::text), true)
             WHERE id = %s
            """,
            (flow_id, flow_state, call_id),
        )


async def load_history(call_id: str, limit: int = 20) -> list[dict[str, Any]]:
    async with _connection() as conn:
        rows = await (
            await conn.execute(
                """
                SELECT speaker, message FROM conversations
                WHERE call_id = %s ORDER BY turn_index DESC LIMIT %s
                """,
                (call_id, limit),
            )
        ).fetchall()
    return list(reversed(rows))
