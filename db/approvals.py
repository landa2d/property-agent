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
    agent offers slots and the tenant picks one; reject closes the case and hands it to the
    management team (D41). The tenant is notified either way; the handyman only when a visit
    is booked.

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
    if kind == "cost":  # a hand-off the team passed to the owner is answered by this (D43)
        conn.execute(
            "UPDATE escalations SET decision = %s, decided_by = 'owner', decided_at = now(),"
            " status = 'resolved' WHERE case_id = %s AND owner_asked_at IS NOT NULL"
            " AND estimate_eur IS NOT NULL AND decision IS NULL",
            (decision, case_id),
        )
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
        # The contract puts it on the owner and the tenant may still be without it: a person
        # takes it up with the owner, whatever the agent says next (D41).
        conn.execute(
            "INSERT INTO escalations (conversation_id, case_id, reason)"
            " SELECT conversation_id, id, %s FROM cases WHERE id = %s",
            (f"[repair_needs_person] case {case_id}: the owner rejected the cost of a repair "
             "the contract puts on the owner; talk to the owner. The tenant may have it done "
             "paying it meanwhile.", case_id),
        )  # fmt: skip
    return case_id
