"""The owner's answer to a tenant's request (D42). Admin role, never an agent tool."""

from __future__ import annotations

from typing import Literal

import psycopg


def decide_request(
    conn: psycopg.Connection, request_id: int, decision: Literal["approved", "rejected"]
) -> int:
    """Record the owner's answer and close the hand-off it came with; returns the request id.
    Runs inside the caller's transaction."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        raise RuntimeError("decide_request must run inside a transaction")
    row = conn.execute(
        "SELECT status, escalation_id FROM owner_requests WHERE id = %s FOR UPDATE",
        (request_id,),
    ).fetchone()
    if row is None or row[0] != "pending":
        raise ValueError(f"request {request_id} is not pending")
    conn.execute(
        "UPDATE owner_requests SET status = %s, decided_at = now() WHERE id = %s",
        (decision, request_id),
    )
    conn.execute("UPDATE escalations SET status = 'resolved' WHERE id = %s", (row[1],))
    return request_id
