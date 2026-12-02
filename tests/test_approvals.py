"""Owner decisions on approval requests (db.approvals)."""

import pytest

from db.approvals import decide_approval
from evals.reference_flow import decide, new_case, request_approval


@pytest.fixture
def pending(seeded):
    """t_01 (c_01, threshold 200): boiler 280 EUR paid by the owner, waiting for approval."""
    with seeded.transaction():
        _, case = new_case(seeded, "t_01", "c_01", "boiler_fault")
        decide(seeded, case, payer="owner", cause="age")
        approval = request_approval(seeded, case)
    return seeded, case, approval


def _notifications(conn, case):
    return sorted(
        conn.execute(
            "SELECT recipient_type, kind FROM notifications WHERE case_id = %s", (case,)
        ).fetchall()
    )


def test_approve_sends_the_case_back_to_booking(pending):
    """D39: the owner approves before any slot; the agent then offers slots to the tenant."""
    conn, case, approval = pending
    with conn.transaction():
        decide_approval(conn, approval, "approved")
    state = conn.execute("SELECT state FROM cases WHERE id = %s", (case,)).fetchone()[0]
    assert state == "payer_decided"
    assert not conn.execute("SELECT 1 FROM bookings WHERE case_id = %s", (case,)).fetchone()
    assert _notifications(conn, case) == [("tenant", "approval_approved")]  # no handyman yet
    actor = conn.execute(
        "SELECT actor FROM case_transitions WHERE case_id = %s ORDER BY id DESC LIMIT 1", (case,)
    ).fetchone()[0]
    assert actor == "owner"


def test_reject_closes_the_case(pending):
    conn, case, approval = pending
    with conn.transaction():
        decide_approval(conn, approval, "rejected")
    state = conn.execute("SELECT state FROM cases WHERE id = %s", (case,)).fetchone()[0]
    assert state == "closed_rejected"
    assert _notifications(conn, case) == [("tenant", "approval_rejected")]


def test_decision_only_once_and_inside_a_transaction(pending):
    conn, _, approval = pending
    with pytest.raises(RuntimeError, match="inside a transaction"):
        decide_approval(conn, approval, "approved")
    with conn.transaction():
        decide_approval(conn, approval, "approved")
    with pytest.raises(ValueError, match="not pending"), conn.transaction():
        decide_approval(conn, approval, "rejected")
