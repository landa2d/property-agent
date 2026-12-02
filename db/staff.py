"""A person from the management team answers a conversation handed to them (D38).

Admin role, like the owner's decisions (D26): the agent role cannot write a staff message
(migration 0016). The message goes into the tenant's chat as it is: it is the team speaking,
not the agent, so the output guard does not rewrite it.
"""

from __future__ import annotations

import psycopg

MAX_REPLY = 2000


class ReplyError(ValueError):
    """Shown to the person replying."""


def reply(conn: psycopg.Connection, escalation_id: int, text: str, *, resolve: bool) -> int:
    """Store the team's reply in the escalation's conversation; returns the message id."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        raise RuntimeError("reply must run inside a transaction")
    text = text.strip()
    if not 1 <= len(text) <= MAX_REPLY:
        raise ReplyError(f"The reply must have between 1 and {MAX_REPLY} characters.")
    row = conn.execute(
        "SELECT e.conversation_id, k.state FROM escalations e LEFT JOIN cases k"
        " ON k.id = e.case_id WHERE e.id = %s FOR UPDATE OF e",
        (escalation_id,),
    ).fetchone()
    if row is None:
        raise ReplyError("No such escalation.")
    message_id = conn.execute(
        "INSERT INTO messages (conversation_id, role, content) VALUES (%s, 'staff', %s)"
        " RETURNING id",
        (row[0], text),
    ).fetchone()[0]
    # A repair case waiting for the team is resolved by a decision, not a reply (D43 review).
    if resolve and row[1] != "escalated":
        conn.execute("UPDATE escalations SET status = 'resolved' WHERE id = %s", (escalation_id,))
    return message_id
