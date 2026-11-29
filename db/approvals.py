"""Owner decisions on approval requests (operator screen, D9). Never an agent tool."""

import datetime as dt
from typing import Literal
from zoneinfo import ZoneInfo

import psycopg

from app.config import get_settings
from db.cases import transition_case
from domain.cases import Actor, CaseState

MADRID = ZoneInfo("Europe/Madrid")


def decide_approval(
    conn: psycopg.Connection, approval_id: int, decision: Literal["approved", "rejected"]
) -> int:
    """Apply the owner's decision; returns the case id. Admin role, inside a transaction.

    A cost approval (kind 'cost'): approve confirms the case and its held booking (tenant and
    handyman notified); reject closes the case (the DB releases the held slot), tenant notified.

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
    if decision == "approved" and kind == "cost":
        held = conn.execute(
            "SELECT s.starts_at FROM bookings b JOIN slots s ON s.id = b.slot_id"
            " WHERE b.case_id = %s AND b.status = 'held'",
            (case_id,),
        ).fetchone()
        tomorrow = get_settings().today + dt.timedelta(days=1)
        if held and held[0].astimezone(MADRID).date() < tomorrow:
            raise ValueError(
                "the held slot has passed: reject this request, or ask the tenant to cancel"
                " the case and report the fault again for a new slot"
            )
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
        transition_case(conn, case_id, CaseState.confirmed, Actor.owner)
        handyman = conn.execute(
            "UPDATE bookings SET status = 'confirmed' WHERE case_id = %s AND status = 'held'"
            " RETURNING handyman_id",
            (case_id,),
        ).fetchone()
        conn.execute(notify, (case_id, "tenant", tenant, "approval_approved"))
        if handyman:
            conn.execute(notify, (case_id, "handyman", handyman[0], "booking_confirmed"))
    else:
        transition_case(conn, case_id, CaseState.closed_rejected, Actor.owner)
        conn.execute(notify, (case_id, "tenant", tenant, "approval_rejected"))
    return case_id
