"""What a conversation left in the database, as plain tables (D31).

Shown under the decision diagram on the trace and scenario screens, and saved with each eval
scenario, so a reader sees the rows behind each step: the case, the booking, the approval, the
notifications to the owner, the handyman and the tenant, and the escalations. Times are in
Madrid time; a booking shows the visit's address. Read with the
read-only web role or as admin in the eval runner; never as the agent.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg

MADRID = ZoneInfo("Europe/Madrid")
TABLES = {
    "cases": (
        ("id", "category", "state", "payer", "estimate_eur", "cause"),
        "SELECT id, category, state, payer, estimated_cost_eur, cause FROM cases"
        " WHERE conversation_id = %(c)s ORDER BY id",
    ),
    "bookings": (
        ("case", "status", "visit", "handyman", "address"),
        "SELECT b.case_id, b.status, s.starts_at, b.handyman_id, p.address FROM bookings b"
        " JOIN slots s ON s.id = b.slot_id JOIN cases k ON k.id = b.case_id"
        " JOIN contracts c ON c.id = k.contract_id JOIN properties p ON p.id = c.property_id"
        " WHERE k.conversation_id = %(c)s ORDER BY b.id",
    ),
    "approvals": (
        ("case", "kind", "amount_eur", "status", "asked", "decided"),
        "SELECT a.case_id, a.kind, a.amount_eur, a.status, a.created_at, a.decided_at"
        " FROM approvals a JOIN cases k ON k.id = a.case_id"
        " WHERE k.conversation_id = %(c)s ORDER BY a.id",
    ),
    "notifications": (
        ("case", "to", "recipient", "kind", "details", "at"),
        "SELECT n.case_id, n.recipient_type, n.recipient_id, n.kind, n.payload, n.created_at"
        " FROM notifications n JOIN cases k ON k.id = n.case_id"
        " WHERE k.conversation_id = %(c)s ORDER BY n.id",
    ),
    "escalations": (
        ("case", "reason", "status", "at"),
        "SELECT case_id, reason, status, created_at FROM escalations"
        " WHERE conversation_id = %(c)s ORDER BY id",
    ),
}


def _plain(value):
    if isinstance(value, dt.datetime):  # Madrid time, as the tenant and the handyman see it
        return value.astimezone(MADRID).strftime("%Y-%m-%d %H:%M")
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):  # a notification's payload: its times too
        return {k: _plain(_when(v)) for k, v in value.items()}
    return value


def _when(value):
    """An ISO timestamp with a zone inside a JSON payload, as a datetime; anything else as is."""
    if isinstance(value, str) and len(value) >= 20 and value[10:11] == "T":
        try:
            parsed = dt.datetime.fromisoformat(value)
        except ValueError:
            return value
        return parsed if parsed.tzinfo else value
    return value


def records(conn: psycopg.Connection, conversation_id: int) -> dict[str, list[dict]]:
    """Each table's rows for the conversation, as JSON-ready dicts."""
    return {
        name: [
            dict(zip(columns, (_plain(v) for v in row), strict=True))
            for row in conn.execute(sql, {"c": conversation_id})
        ]
        for name, (columns, sql) in TABLES.items()
    }
