"""Owner decisions on approval requests (db.approvals)."""

import pytest

from db.approvals import decide_approval
from evals.reference_flow import decide, new_case, offer, request_approval, slot_status


@pytest.fixture
def pending(seeded):
    """t_01 (c_01, threshold 200): boiler 280 EUR paid by the owner, waiting for approval."""
    with seeded.transaction():
        _, case = new_case(seeded, "t_01", "c_01", "boiler_fault")
        decide(seeded, case, payer="owner", cause="age")
        (slot,) = offer(seeded, case)
        approval = request_approval(seeded, case, slot)
    return seeded, case, slot, approval


def _notifications(conn, case):
    return sorted(
        conn.execute(
            "SELECT recipient_type, kind FROM notifications WHERE case_id = %s", (case,)
        ).fetchall()
    )


def test_approve_confirms_case_and_booking(pending):
    conn, case, slot, approval = pending
    with conn.transaction():
        decide_approval(conn, approval, "approved")
    state, booking = conn.execute(
        "SELECT k.state, b.status FROM cases k JOIN bookings b ON b.case_id = k.id WHERE k.id = %s",
        (case,),
    ).fetchone()
    assert (state, booking, slot_status(conn, slot)) == ("confirmed", "confirmed", "booked")
    assert _notifications(conn, case) == [
        ("handyman", "booking_confirmed"),
        ("tenant", "approval_approved"),
    ]
    actor = conn.execute(
        "SELECT actor FROM case_transitions WHERE case_id = %s ORDER BY id DESC LIMIT 1", (case,)
    ).fetchone()[0]
    assert actor == "owner"


def test_reject_closes_case_and_frees_slot(pending):
    conn, case, slot, approval = pending
    with conn.transaction():
        decide_approval(conn, approval, "rejected")
    state = conn.execute("SELECT state FROM cases WHERE id = %s", (case,)).fetchone()[0]
    assert (state, slot_status(conn, slot)) == ("closed_rejected", "free")
    assert _notifications(conn, case) == [("tenant", "approval_rejected")]


def test_decision_only_once_and_inside_a_transaction(pending):
    conn, _, _, approval = pending
    with pytest.raises(RuntimeError, match="inside a transaction"):
        decide_approval(conn, approval, "approved")
    with conn.transaction():
        decide_approval(conn, approval, "approved")
    with pytest.raises(ValueError, match="not pending"), conn.transaction():
        decide_approval(conn, approval, "rejected")
