"""Owner decisions on approval requests (operator screen, D9). Never an agent tool."""

from typing import Literal

import psycopg

from db.cases import transition_case
from domain.cases import Actor, CaseState


def decide_approval(
    conn: psycopg.Connection, approval_id: int, decision: Literal["approved", "rejected"]
) -> int:
    """Apply the owner's decision; returns the case id. Admin role, inside a transaction.

    A cost approval (kind 'cost', D39): approve sends the case back to payer_decided, so the
    agent offers slots and the tenant picks one; reject closes the case. The tenant is
    notified either way; the handyman only when a visit is booked.

    A review of who pays (kind 'payer', D28): approve makes the owner the payer, reject keeps
    the tenant; either way the case goes back to payer_decided and the tenant is notified.
    """
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        raise RuntimeError("decide_approval must run inside a transaction")
    row = conn.execute(
        "SELECT case_id, status, kind FROM approvals WHERE id = %s FOR UPDATE", (approval_id,)
    ).fetchone()
    if row is None or row[1] != "pending":
        raise ValueError(f"approval {approval_id} is not pending")
    case_id, _, kind = row
    conn.execute(
        "UPDATE approvals SET status = %s, decided_at = now() WHERE id = %s",
        (decision, approval_id),
    )
    tenant = conn.execute("SELECT tenant_id FROM cases WHERE id = %s", (case_id,)).fetchone()[0]
    notify = (
        "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind)"
        " VALUES (%s, %s, %s, %s)"
    )
    if kind == "payer":
        payer = "owner" if decision == "approved" else None
        transition_case(conn, case_id, CaseState.payer_decided, Actor.owner, payer=payer)
        conn.execute(notify, (case_id, "tenant", tenant, f"review_{decision}"))
    elif decision == "approved":
        transition_case(conn, case_id, CaseState.payer_decided, Actor.owner)
        conn.execute(notify, (case_id, "tenant", tenant, "approval_approved"))
    else:
        transition_case(conn, case_id, CaseState.closed_rejected, Actor.owner)
        conn.execute(notify, (case_id, "tenant", tenant, "approval_rejected"))
    return case_id
