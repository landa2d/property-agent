"""Conversation records the agent writes, always inside a tenant transaction (rule 4, D17).

Shared by the stub agent (Phase 3) and the real agent loop (Phase 4).
"""

from dataclasses import dataclass, field

import psycopg
from psycopg.types.json import Jsonb


def start_conversation(conn: psycopg.Connection, tenant_id: str, contract_id: str) -> int:
    return conn.execute(
        "INSERT INTO conversations (tenant_id, contract_id) VALUES (%s, %s) RETURNING id",
        (tenant_id, contract_id),
    ).fetchone()[0]


def add_message(conn: psycopg.Connection, conversation_id: int, role: str, content: str) -> int:
    """Store a message; returns the turn number (count of the messages that start a turn so
    far: the tenant's, and the system notices that make the agent speak, D38)."""
    conn.execute(
        "INSERT INTO messages (conversation_id, role, content) VALUES (%s, %s, %s)",
        (conversation_id, role, content),
    )
    return conn.execute(
        "SELECT count(*) FROM messages WHERE conversation_id = %s AND role IN ('user', 'event')",
        (conversation_id,),
    ).fetchone()[0]


def escalate(
    conn: psycopg.Connection, conversation_id: int, reason: str, case_id: int | None = None
) -> int:
    return conn.execute(
        "INSERT INTO escalations (conversation_id, case_id, reason) VALUES (%s, %s, %s)"
        " RETURNING id",
        (conversation_id, case_id, reason),
    ).fetchone()[0]


@dataclass
class EventLog:
    """Appends agent_events for one turn; the sequence number is allocated here, not by the
    agent role (which cannot read the log)."""

    conversation_id: int
    turn: int
    seq: int = field(default=0)

    def log(
        self,
        conn: psycopg.Connection,
        kind: str,
        payload: dict,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cache_read_tokens: int | None = None,
        cost_usd: float | None = None,
        latency_ms: int | None = None,
    ) -> None:
        self.seq += 1
        conn.execute(
            "INSERT INTO agent_events (conversation_id, turn, seq, kind, payload, input_tokens,"
            " output_tokens, cache_read_tokens, cost_usd, latency_ms)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                self.conversation_id,
                self.turn,
                self.seq,
                kind,
                Jsonb(payload),
                input_tokens,
                output_tokens,
                cache_read_tokens,
                cost_usd,
                latency_ms,
            ),
        )
