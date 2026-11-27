"""Tenant-scoped database access for the agent (rule 1, D6, D13).

Every agent request runs inside `tenant_transaction`: a transaction on an `agent_app`
connection with `app.tenant_id` set from the server-side session, never from model output.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

from app.config import get_settings

AGENT_ROLE = "agent_app"


def connect_agent() -> psycopg.Connection:
    # autocommit: every tenant_transaction is a real transaction, never a savepoint inside an
    # implicit one (a savepoint would let app.tenant_id outlive the block).
    return psycopg.connect(get_settings().agent_database_url, autocommit=True)


@contextmanager
def tenant_transaction(conn: psycopg.Connection, tenant_id: str) -> Iterator[psycopg.Connection]:
    """Open a transaction bound to `tenant_id`. The setting ends with the transaction."""
    if not tenant_id:
        raise ValueError("tenant_id is required")
    if conn.info.user != AGENT_ROLE:  # an admin connection would bypass RLS
        raise PermissionError(f"tenant transactions must run as {AGENT_ROLE}, not {conn.info.user}")
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise RuntimeError("connection already in a transaction; tenant scope would leak")
    with conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        yield conn
