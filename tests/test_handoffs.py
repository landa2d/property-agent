"""Resolving what was handed to a person (D43): the team approves, rejects or asks the owner."""

import psycopg
import pytest

from agent.context import case_status
from agent.tools import ToolError
from agent.tools.escalation import escalate
from agent.tools.repairs import book_slot, find_slots, open_case
from db import handoffs
from db.approvals import decide_approval
from db.session import connect_agent, tenant_transaction
from tests.test_repairs import call, notifications, session_for, slot_status, state
from tests.test_requests import tenant_of
from tests.test_web import HX, client  # noqa: F401

OVEN = {"category": "other_appliance", "description": "El horno no funciona desde ayer"}


@pytest.fixture
def oven(seeded):
    """c_14 (threshold 200): an appliance the owner arranges, handed to the team by code."""
    s = session_for(tenant_of(seeded, "c_14"), "c_14")
    case = call(open_case, s, **OVEN)["case_id"]
    (escalation,) = seeded.execute(
        "SELECT id FROM escalations WHERE case_id = %s", (case,)
    ).fetchone()
    return s, case, escalation


def decide(conn, escalation, action, **kw):
    with conn.transaction():
        return handoffs.decide(conn, escalation, action, **kw)


def test_a_handed_over_repair_waits_for_the_team(seeded, oven):
    s, case, _ = oven
    assert state(seeded, case) == "escalated"
    with pytest.raises(ToolError, match="with a person"):
        call(find_slots, s, case_id=case)


def test_the_team_approves_a_repair_and_it_goes_on_to_a_visit(seeded, oven):
    s, case, escalation = oven
    done = decide(seeded, escalation, "approve", payer="owner", estimate=150)
    assert done.repair is True
    row = seeded.execute(
        "SELECT state, payer, estimated_cost_eur FROM cases WHERE id = %s", (case,)
    ).fetchone()
    assert row == ("payer_decided", "owner", 150)
    assert seeded.execute(
        "SELECT decision, decided_by, status FROM escalations WHERE id = %s", (escalation,)
    ).fetchone() == ("approved", "team", "resolved")
    slots = [x["slot_id"] for x in call(find_slots, s, case_id=case)["slots"]]
    call(book_slot, s, case_id=case, slot_id=slots[0], tenant_accepts_cost=False)
    assert (state(seeded, case), slot_status(seeded, slots[0])) == ("confirmed", "booked")
    assert notifications(seeded, case)[-1] == ("handyman", "booking_confirmed")
    with pytest.raises(handoffs.HandoffError, match="already resolved"):
        decide(seeded, escalation, "reject")


def test_above_the_owners_limit_only_the_owner_approves(seeded, oven):
    s, case, escalation = oven
    with pytest.raises(handoffs.HandoffError, match="only the owner"):
        decide(seeded, escalation, "approve", payer="owner", estimate=900)
    decide(seeded, escalation, "ask_owner", estimate=900)
    assert state(seeded, case) == "pending_owner_approval"
    assert ("owner", "approval_requested") in notifications(seeded, case)
    with pytest.raises(handoffs.HandoffError, match="with the owner"):
        decide(seeded, escalation, "approve", payer="owner", estimate=900)
    (approval,) = seeded.execute(
        "SELECT id FROM approvals WHERE case_id = %s AND status = 'pending'", (case,)
    ).fetchone()
    with seeded.transaction():
        decide_approval(seeded, approval, "approved")
    assert seeded.execute(
        "SELECT decision, decided_by, status FROM escalations WHERE id = %s", (escalation,)
    ).fetchone() == ("approved", "owner", "resolved")
    slots = [x["slot_id"] for x in call(find_slots, s, case_id=case)["slots"]]
    call(book_slot, s, case_id=case, slot_id=slots[0], tenant_accepts_cost=False)
    assert state(seeded, case) == "confirmed"


def test_the_tenant_may_be_the_payer_and_must_accept(seeded, oven):
    s, case, escalation = oven
    decide(seeded, escalation, "approve", payer="tenant", estimate=900)  # no owner limit
    slots = [x["slot_id"] for x in call(find_slots, s, case_id=case)["slots"]]
    with pytest.raises(ToolError, match="accept the cost"):
        call(book_slot, s, case_id=case, slot_id=slots[0], tenant_accepts_cost=False)


def test_the_team_rejects_a_repair(seeded, oven):
    _, case, escalation = oven
    decide(seeded, escalation, "reject")
    assert state(seeded, case) == "cancelled"


def test_a_question_goes_to_the_owner_and_back(seeded):
    s = session_for(tenant_of(seeded, "c_14"), "c_14")
    reason = "Pide un descuento en el alquiler de diciembre."
    eid = call(escalate, s, kind="management_decision", reason=reason)["escalation_id"]
    with pytest.raises(handoffs.HandoffError, match="team decides it first"):
        decide(seeded, eid, "owner_approve")
    decide(seeded, eid, "ask_owner")
    with pytest.raises(handoffs.HandoffError, match="with the owner"):
        decide(seeded, eid, "approve")
    decide(seeded, eid, "owner_reject")
    assert seeded.execute(
        "SELECT decision, decided_by FROM escalations WHERE id = %s", (eid,)
    ).fetchone() == ("rejected", "owner")
    with connect_agent() as conn, tenant_transaction(conn, s.tenant_id, s.contract_id):
        block = case_status(conn, s)
    assert f"Hand-off {eid}" in block and "rejected by the owner" in block


def test_a_request_to_the_owner_is_not_decided_here(seeded):
    from agent.tools.requests import ask_owner_permission

    s = session_for(tenant_of(seeded, "c_14"), "c_14")
    call(ask_owner_permission, s, field="pets", request="Tener un gato en el piso.")
    (eid,) = seeded.execute("SELECT escalation_id FROM owner_requests").fetchone()
    with pytest.raises(handoffs.HandoffError, match="request to the owner"):
        decide(seeded, eid, "approve")


def test_neither_the_agent_nor_raw_sql_skips_the_team_or_the_owner(seeded, oven):
    s, case, escalation = oven
    with connect_agent() as conn:
        with pytest.raises(psycopg.Error), tenant_transaction(conn, s.tenant_id, s.contract_id):
            conn.execute(
                "INSERT INTO escalations (conversation_id, reason, decision, decided_by,"
                " decided_at) VALUES (%s, 'x', 'approved', 'team', now())",
                (s.conversation_id,),
            )
        with pytest.raises(psycopg.Error), tenant_transaction(conn, s.tenant_id, s.contract_id):
            conn.execute("UPDATE cases SET state = 'payer_decided' WHERE id = %s", (case,))
    with pytest.raises(psycopg.errors.RaiseException, match="recorded approval"), \
            seeded.transaction():  # fmt: skip
        seeded.execute("SELECT set_config('app.actor', 'operator', true)")
        seeded.execute(
            "UPDATE cases SET state = 'payer_decided', payer = 'owner', estimated_cost_eur = 100"
            " WHERE id = %s",
            (case,),
        )
    with pytest.raises(psycopg.errors.RaiseException, match="owner must approve"), \
            seeded.transaction():  # fmt: skip
        seeded.execute(
            "UPDATE escalations SET decision = 'approved', decided_by = 'team',"
            " decided_at = now(), payer = 'owner', estimate_eur = 900 WHERE id = %s",
            (escalation,),
        )
        seeded.execute("SELECT set_config('app.actor', 'operator', true)")
        seeded.execute(
            "UPDATE cases SET state = 'payer_decided', payer = 'owner', estimated_cost_eur = 900"
            " WHERE id = %s",
            (case,),
        )


def test_the_team_decides_in_the_live_view_and_the_tenant_is_told(client, seeded):  # noqa: F811
    from agent.interface import Session
    from agent.stub import STUB_NEWS

    tenant = tenant_of(seeded, "c_14")
    r = client.post("/chat", data={"tenant_id": tenant, "contract_id": "c_14", "live": "1"},
                    headers=HX)  # fmt: skip
    public_id = r.headers["HX-Redirect"].rsplit("/", 1)[1]
    conversation = seeded.execute(
        "SELECT id FROM conversations WHERE public_id = %s", (public_id,)
    ).fetchone()[0]
    s = Session(tenant, "c_14", conversation)
    case = call(open_case, s, **OVEN)["case_id"]
    (eid,) = seeded.execute("SELECT id FROM escalations WHERE case_id = %s", (case,)).fetchone()
    panel = client.get(f"/live/{public_id}/case").text
    assert f'hx-post="/escalations/{eid}/decide"' in panel and 'name="estimate"' in panel
    page = client.get(f"/escalations/{eid}").text
    assert "Ask the owner" in page and 'hx-target="#escalation-body"' in page

    data = {"action": "approve", "payer": "owner", "estimate": "150", "live": "1",
            "note": "Hola Teresa, el propietario cambia el horno."}  # fmt: skip
    assert client.post(f"/escalations/{eid}/decide", data=data).status_code == 403
    too_much = client.post(f"/escalations/{eid}/decide", headers=HX,
                           data={**data, "estimate": "900"}).text  # fmt: skip
    assert "only the owner can approve it" in too_much
    done = client.post(f"/escalations/{eid}/decide", data=data, headers=HX).text
    assert "Approved as the team" in done and "Approved by the team" in done
    roles = [
        r
        for (r,) in seeded.execute(
            "SELECT role FROM messages WHERE conversation_id = %s ORDER BY id", (conversation,)
        )
    ]
    assert roles[-3:] == ["staff", "event", "assistant"]  # the note, the notice, the reply
    (notice,) = seeded.execute(
        "SELECT content FROM messages WHERE conversation_id = %s AND role = 'event'",
        (conversation,),
    ).fetchone()
    assert "la paga el propietario" in notice and "150 €" in notice
    assert STUB_NEWS in client.get(f"/chat/{public_id}").text
    assert state(seeded, case) == "payer_decided"
    story = client.get(f"/cases/{case}").text.split("What happened", 1)[1]
    assert story.index("The team approved it: owner pays 150 €") < story.index(
        "Back to booking after the team"
    )
    assert "Electrodoméstico del piso" in notice


# ---------------------------------------------------------------- D43 review fixes


def test_a_reply_cannot_strand_a_repair_waiting_for_the_team(seeded, oven):
    from db import staff

    _, case, escalation = oven
    with seeded.transaction():
        staff.reply(seeded, escalation, "Lo estamos mirando.", resolve=True)
    assert seeded.execute(
        "SELECT status FROM escalations WHERE id = %s", (escalation,)
    ).fetchone() == ("open",)
    # One resolved by a reply before this fix can still be decided.
    with seeded.transaction():
        seeded.execute("UPDATE escalations SET status = 'resolved' WHERE id = %s", (escalation,))
    decide(seeded, escalation, "approve", payer="owner", estimate=150)
    assert state(seeded, case) == "payer_decided"


def test_escalating_while_the_owner_decides_keeps_the_owners_answer(seeded, oven):
    s, case, escalation = oven
    with pytest.raises(ToolError, match="already with the management team"):
        call(escalate, s, kind="repair_needs_person", reason="Quiere que lo vea una persona ya.",
             case_id=case)  # fmt: skip
    decide(seeded, escalation, "ask_owner", estimate=900)
    second = call(escalate, s, kind="repair_needs_person",
                  reason="Insiste en que lo vea una persona.", case_id=case)  # fmt: skip
    assert state(seeded, case) == "pending_owner_approval"  # still with the owner
    with pytest.raises(handoffs.HandoffError, match="not waiting for the team"):
        decide(seeded, second["escalation_id"], "approve", payer="owner", estimate=900)
    (approval,) = seeded.execute(
        "SELECT id FROM approvals WHERE case_id = %s AND status = 'pending'", (case,)
    ).fetchone()
    with seeded.transaction():
        decide_approval(seeded, approval, "approved")
    assert state(seeded, case) == "payer_decided"
    assert seeded.execute(
        "SELECT status FROM escalations WHERE id = %s", (second["escalation_id"],)
    ).fetchone() == ("open",)  # unrelated to the cost: the team still answers it


def test_approving_a_case_that_is_not_with_the_team_is_refused(seeded):
    from tests.test_repairs import rejected

    s = session_for("t_01", "c_01")
    case = rejected(seeded, s)  # D41 hands the rejection to the team
    (eid,) = seeded.execute("SELECT id FROM escalations WHERE case_id = %s", (case,)).fetchone()
    with pytest.raises(handoffs.HandoffError, match="not waiting for the team"):
        decide(seeded, eid, "approve")
    assert state(seeded, case) == "closed_rejected"
