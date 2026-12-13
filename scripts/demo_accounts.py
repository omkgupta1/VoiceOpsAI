#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2", "bcrypt>=4.2"]
# ///
"""
Demo accounts for the three portals, on top of whatever flights are loaded.

  * Staff: one admin and three supervisors (the old CX agents were folded in).
  * A customer login for every customer (password `voiceops123`), each with a
    different number of trips: from a couple to a frequent flyer.
  * Some trips cancelled, with refunds in every state (pending, processing,
    approved, rejected), so the portal and the admin's refund queue have
    something to show.
  * A handful of escalated conversations in the supervisors' queue.

Safe to run again: logins are upserted (and put back to their demo state:
password, active, default preferences), and the refund and ticket steps only
run for customers and queues that don't have any yet. Run after flights exist
(`make seed`, or a real-flight sync), so there are bookings to hand out.

Usage:  uv run scripts/demo_accounts.py
"""

from __future__ import annotations

import os
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import bcrypt
import psycopg
from psycopg.types.json import Json

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "voiceops123"  # noqa: S105 -- the documented demo password, dev only
GREEN, DIM, RESET = "\033[32m", "\033[2m", "\033[0m"
rng = random.Random(2026)
# References must be new on every run (they're unique), so not from the seeded rng.
fresh = random.SystemRandom()

STAFF = [
    ("admin@voiceops.ai", "Om Gupta", "ADMIN"),
    ("supervisor@voiceops.ai", "Divya Rao", "SUPERVISOR"),
    ("agent1@voiceops.ai", "Rohan Das", "SUPERVISOR"),
    ("agent2@voiceops.ai", "Fatima Sheikh", "SUPERVISOR"),
]

# How many trips each customer has, relative to the others (by email). All
# different, from a rare flyer to a frequent one.
WEIGHTS = {
    "arjun.mehta@example.com": 2,
    "vikram.singh@example.com": 3,
    "ananya.sharma@example.com": 5,
    "kavya.reddy@example.com": 6,
    "nisha.gupta@example.com": 7,
    "sneha.iyer@example.com": 8,
    "rahul.verma@example.com": 9,
    "meera.joshi@example.com": 10,
    "karthik.menon@example.com": 11,
    "priya.nair@example.com": 12,
    "aditya.bose@example.com": 14,
    "imran.khan@example.com": 17,
}

REFUND_STATES = ["PENDING", "COMPLETED", "PROCESSING", "REJECTED", "PENDING", "COMPLETED"]

TICKETS = [
    # (customer email, subject, priority, status, turns)
    ("imran.khan@example.com", "Wants compensation for a 3-hour delay", "HIGH", "OPEN", [
        "My flight was delayed three hours yesterday and I missed a meeting. I want compensation.",
        "I'm sorry about the delay. Compensation claims need a person to review, so I'm "
        "passing you to a colleague now.",
    ]),
    ("priya.nair@example.com", "Wheelchair assistance at Delhi T3", "URGENT", "OPEN", [
        "I need a wheelchair at the gate for my father on my next flight.",
        "Of course. I can't arrange assistance myself, so I'm handing this to a supervisor "
        "who will confirm it with the airport.",
    ]),
    ("rahul.verma@example.com", "Disputes a rejected refund", "MEDIUM", "IN_PROGRESS", [
        "My refund was rejected but my fare was refundable. Why?",
        "I can see the refund was declined. A supervisor can review that decision, so I've "
        "escalated it for you.",
    ]),
    ("meera.joshi@example.com", "Name spelled wrong on the booking", "MEDIUM", "OPEN", [
        "My surname is misspelled on my ticket. Can you fix it?",
        "Name corrections need identity checks I can't do on a call, so I'm passing this to "
        "a colleague.",
    ]),
    ("karthik.menon@example.com", "Bag didn't arrive in Bengaluru", "HIGH", "RESOLVED", [
        "My checked bag didn't come out at Bengaluru.",
        "I'm sorry. Baggage claims are handled by our ground team; I'm escalating it now.",
    ]),
]


def env_value(name: str) -> str:
    if value := os.environ.get(name):
        return value
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip().startswith(f"{name}="):
                return line.split("=", 1)[1].strip().strip("\"'")
    return ""


def logins(conn: psycopg.Connection, password_hash: str) -> int:
    for email, name, role in STAFF:
        conn.execute(
            """
            INSERT INTO users (email, password_hash, full_name, role)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (email) DO UPDATE SET role = excluded.role, full_name = excluded.full_name,
                password_hash = excluded.password_hash, is_active = true, preferences = '{}'
            """,
            (email, password_hash, name, role),
        )
    customers = conn.execute(
        "SELECT id, full_name, email FROM customers WHERE email IS NOT NULL").fetchall()
    for customer_id, name, email in customers:
        conn.execute(
            """
            INSERT INTO users (email, password_hash, full_name, role, customer_id)
            VALUES (%s, %s, %s, 'USER', %s)
            ON CONFLICT (email) DO UPDATE SET customer_id = excluded.customer_id,
                                              role = 'USER', full_name = excluded.full_name,
                                              password_hash = excluded.password_hash,
                                              is_active = true, preferences = '{}'
            """,
            (email, password_hash, name, customer_id),
        )
    return len(customers)


def spread_bookings(conn: psycopg.Connection) -> dict[str, int]:
    """Give each customer a different share of the bookings, by WEIGHTS."""
    customers = {email: cid for cid, email in conn.execute(
        "SELECT id, email FROM customers WHERE email = ANY(%s)", (list(WEIGHTS),)).fetchall()}
    bookings = [row[0] for row in conn.execute(
        """
        SELECT b.id FROM bookings b JOIN flights f ON f.id = b.flight_id
        ORDER BY f.scheduled_departure, b.pnr
        """).fetchall()]
    if not bookings or not customers:
        return {}
    weights = {email: w for email, w in WEIGHTS.items() if email in customers}
    total = sum(weights.values())
    # Largest remainder: shares add up to exactly the number of bookings.
    raw = {email: len(bookings) * w / total for email, w in weights.items()}
    shares = {email: int(value) for email, value in raw.items()}
    for email in sorted(raw, key=lambda e: raw[e] - shares[e], reverse=True)[
            :len(bookings) - sum(shares.values())]:
        shares[email] += 1

    # Interleave so everyone gets a mix of dates rather than one block each.
    owners = [email for email, n in shares.items() for _ in range(n)]
    rng.shuffle(owners)
    for booking_id, email in zip(bookings, owners, strict=True):
        conn.execute("UPDATE bookings SET customer_id = %s WHERE id = %s",
                     (customers[email], booking_id))
    return shares


def refunds(conn: psycopg.Connection) -> int:
    """Cancel a few trips per customer, with refunds in every state."""
    deciders = [row[0] for row in conn.execute(
        "SELECT id FROM users WHERE role = 'ADMIN'").fetchall()]
    made = 0
    for (customer_id,) in conn.execute("SELECT id FROM customers").fetchall():
        trips, refunded = conn.execute(
            """
            SELECT count(*), count(r.id) FROM bookings b
              LEFT JOIN refunds r ON r.booking_id = b.id
             WHERE b.customer_id = %s
            """, (customer_id,)).fetchone()
        upcoming = conn.execute(
            """
            SELECT b.id, b.fare_amount, b.currency FROM bookings b
              JOIN flights f ON f.id = b.flight_id
             WHERE b.customer_id = %s AND b.status = 'CONFIRMED'
               AND f.scheduled_departure > now()
             ORDER BY f.scheduled_departure DESC
            """, (customer_id,)).fetchall()
        # About one trip in five ends up cancelled with a refund, keeping at
        # least one upcoming trip to talk to the agent about. Counted against
        # what's already there, so running again doesn't cancel more.
        wanted = max(0, min(trips // 5 - refunded, len(upcoming) - 1))
        for index, (booking_id, fare, currency) in enumerate(upcoming[:wanted]):
            state = REFUND_STATES[(made + index) % len(REFUND_STATES)]
            requested = datetime.now(UTC) - timedelta(hours=rng.randint(2, 60))
            conn.execute(
                """
                UPDATE bookings SET status = 'CANCELLED', cancelled_at = %s, is_refundable = true
                 WHERE id = %s
                """, (requested, booking_id))
            decided = state in ("COMPLETED", "REJECTED")
            conn.execute(
                """
                INSERT INTO refunds (booking_id, reference, amount, currency, status,
                                     requested_at, processed_at, decided_by, decision_note)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (booking_id, "RF" + "".join(fresh.choices("0123456789", k=6)), fare, currency,
                 state, requested,
                 requested + timedelta(hours=rng.randint(1, 20)) if decided else None,
                 deciders[0] if decided and deciders else None,
                 "Cancelled outside the fare's refund window" if state == "REJECTED"
                 else "Refunded to the original payment method" if state == "COMPLETED"
                 else None),
            )
            made += 1
    return made


def tickets(conn: psycopg.Connection) -> int:
    """Escalated conversations for the supervisors' queue (each once)."""
    supervisor = conn.execute(
        "SELECT id FROM users WHERE email = 'supervisor@voiceops.ai'").fetchone()
    made = 0
    for email, subject, priority, status, (said, replied) in TICKETS:
        row = conn.execute("SELECT id FROM customers WHERE email = %s", (email,)).fetchone()
        if not row or conn.execute("SELECT 1 FROM support_tickets WHERE subject = %s",
                                   (subject,)).fetchone():
            continue
        customer_id = row[0]
        started = datetime.now(UTC) - timedelta(hours=rng.randint(1, 30))
        call_id = conn.execute(
            """
            INSERT INTO calls (customer_id, status, channel, primary_intent, escalation_status,
                               escalation_reason, started_at, ended_at, started_by)
            VALUES (%s, 'ESCALATED', 'browser-realtime', 'SPEAK_TO_HUMAN', %s, %s, %s, %s,
                    (SELECT id FROM users WHERE customer_id = %s))
            RETURNING id
            """,
            (customer_id, "RESOLVED" if status == "RESOLVED" else "ESCALATED", subject,
             started, started + timedelta(minutes=2), customer_id),
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO conversations (call_id, turn_index, speaker, message, intent, tool_calls)
            VALUES (%s, 0, 'CUSTOMER', %s, 'SPEAK_TO_HUMAN', '[]'),
                   (%s, 1, 'AGENT', %s, 'SPEAK_TO_HUMAN', %s)
            """,
            (call_id, said, call_id, replied,
             Json([{"name": "escalate_to_human", "arguments": {"reason": subject}, "ok": True,
                    "duration_ms": 4, "error_code": None, "error_message": None}])),
        )
        conn.execute(
            """
            INSERT INTO support_tickets (reference, call_id, customer_id, subject, priority,
                                         status, assigned_to, created_at, resolved_at, resolution)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            ("TK" + "".join(fresh.choices("0123456789", k=6)), call_id, customer_id, subject,
             priority, status,
             supervisor[0] if supervisor and status in ("IN_PROGRESS", "RESOLVED") else None,
             started + timedelta(minutes=2),
             started + timedelta(hours=3) if status == "RESOLVED" else None,
             "Bag traced to Delhi; delivered to the customer's address the next morning."
             if status == "RESOLVED" else None),
        )
        made += 1
    return made


def main() -> None:
    url = env_value("DATABASE_URL") or sys.exit("DATABASE_URL not set — run `make setup`")
    password_hash = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=10)).decode()
    with psycopg.connect(url) as conn, conn.transaction():
        customers = logins(conn, password_hash)
        shares = spread_bookings(conn)
        refunded = refunds(conn)
        queued = tickets(conn)

    print(f"{GREEN}✓{RESET} {len(STAFF)} staff, {customers} customer logins "
          f"{DIM}(password {PASSWORD}){RESET}")
    for email, count in sorted(shares.items(), key=lambda item: -item[1]):
        print(f"  {DIM}{count:>3} trips{RESET}  {email}")
    print(f"{GREEN}✓{RESET} {refunded} refunds across every state, {queued} escalation tickets")


if __name__ == "__main__":
    main()
