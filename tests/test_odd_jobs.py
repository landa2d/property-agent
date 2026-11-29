"""Paid odd jobs and the owner's review of who pays (D28): each precondition has an allowed and
a refused path (rule 3), and the DB keeps the payer rules for every role (D16)."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from agent.context import case_status
from agent.tools import ToolError
from agent.tools.repairs import (
    ask_owner_to_review,
    book_slot,
    cancel_case,
    find_slots,
    open_case,
    set_fault_cause,
)
from app.main import app
from db.approvals import decide_approval
from db.cases import transition_case
from db.session import connect_agent, tenant_transaction
from domain.cases import Actor, CaseState
from domain.models import Party
from domain.repairs import owner_review_allowed, service_payer
from evals.reference_flow import act_as, new_case
from tests.test_repairs import call, decided, notifications, offered, session_for, state

REASON = "Dice que el horno es del piso y que no lo ha roto él."
WHY = "Montar un mueble nuevo no es una avería de la vivienda."


@pytest.fixture
def s01(seeded):  # c_01: threshold 200, tenant pays daily wear and misuse
    return session_for("t_01", "c_01")


def odd_job(session) -> int:
    return call(
        open_case,
        session,
        category="odd_job",
        description="Quiere que le monten una estantería",
        why_not_a_repair=WHY,
    )["case_id"]


def review(session, case) -> int:
    return call(ask_owner_to_review, session, case_id=case, reason=REASON)["approval_id"]


def owner_decides(conn, approval, decision):
    with conn.transaction():
        decide_approval(conn, approval, decision)


def payer(conn, case):
    return conn.execute("SELECT payer FROM cases WHERE id = %s", (case,)).fetchone()[0]


def refused(match):
    return pytest.raises(psycopg.errors.RaiseException, match=match)


# ---------------------------------------------------------------- domain


def test_a_service_is_paid_by_the_tenant():
    decision = service_payer(40)
    assert decision.payer == Party.tenant and "40 EUR" in decision.rule


def test_owner_review_only_once_and_only_for_what_the_tenant_pays():
    assert owner_review_allowed(Party.tenant, 0)
    assert not owner_review_allowed(Party.tenant, 1)
    assert not owner_review_allowed(Party.owner, 0)
    assert not owner_review_allowed(None, 0)


# ---------------------------------------------------------------- odd jobs


def test_odd_job_is_priced_from_the_catalogue_and_paid_by_the_tenant(seeded, s01):
    with pytest.raises(ToolError, match="why_not_a_repair"):
        call(open_case, s01, category="odd_job", description="Montar un armario nuevo")
    result = call(
        open_case,
        s01,
        category="odd_job",
        description="Montar un armario nuevo",
        why_not_a_repair=WHY,
    )
    assert (result["payer"], result["estimate_eur"]) == ("tenant", 40)
    assert "2 hours" in result["next"] and "cancel_case" in result["next"]
    assert state(seeded, result["case_id"]) == "payer_decided"
    with pytest.raises(ToolError, match="already has its cause decided"):
        call(set_fault_cause, s01, case_id=result["case_id"], cause="age", justification="Viejo")


def test_odd_job_does_not_depend_on_the_repair_clause(seeded):
    tenant = seeded.execute(
        "SELECT tenant_id FROM contract_tenants WHERE contract_id = 'c_13'"
    ).fetchone()[0]  # c_13's repair clause is ambiguous; an odd job is not a repair
    session = session_for(tenant, "c_13")
    case = odd_job(session)
    assert state(seeded, case) == "payer_decided" and payer(seeded, case) == "tenant"


def test_odd_job_is_booked_with_a_general_handyman_once_the_tenant_accepts(seeded, s01):
    case = odd_job(s01)
    slots = call(find_slots, s01, case_id=case)["slots"]
    assert slots
    skills = seeded.execute(
        "SELECT h.skills FROM slots s JOIN handymen h ON h.id = s.handyman_id WHERE s.id = %s",
        (slots[0]["slot_id"],),
    ).fetchone()[0]
    assert "general" in skills
    with pytest.raises(ToolError, match="accept the cost"):
        call(book_slot, s01, case_id=case, slot_id=slots[0]["slot_id"], tenant_accepts_cost=False)
    call(book_slot, s01, case_id=case, slot_id=slots[0]["slot_id"], tenant_accepts_cost=True)
    assert state(seeded, case) == "confirmed"


def test_the_db_keeps_an_odd_job_on_the_tenant(seeded):
    with refused("paid by the tenant"), seeded.transaction():
        _, case = new_case(seeded, "t_01", "c_01", "odd_job")
        seeded.execute(
            "UPDATE cases SET payer = 'owner', state = 'payer_decided' WHERE id = %s", (case,)
        )
    with seeded.transaction():  # no cause needed for a service
        _, case = new_case(seeded, "t_01", "c_01", "odd_job")
        seeded.execute(
            "UPDATE cases SET payer = 'tenant', state = 'payer_decided' WHERE id = %s", (case,)
        )
    # a repair still needs its cause
    with refused("payer and cause must be set"), seeded.transaction():
        _, case = new_case(seeded, "t_01", "c_01", "dripping_tap")
        seeded.execute(
            "UPDATE cases SET payer = 'tenant', state = 'payer_decided' WHERE id = %s", (case,)
        )


# ---------------------------------------------------------------- owner review


def test_review_waits_for_the_owner(seeded, s01):
    case = odd_job(s01)
    approval = review(s01, case)
    assert state(seeded, case) == "pending_owner_review"
    kind, amount, reason = seeded.execute(
        "SELECT kind, amount_eur, reason FROM approvals WHERE id = %s", (approval,)
    ).fetchone()
    assert (kind, amount, reason) == ("payer", 40, REASON)
    assert notifications(seeded, case) == [("owner", "review_requested")]
    with pytest.raises(ToolError, match="reviewing who pays"):
        call(find_slots, s01, case_id=case)
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):
        assert "Owner review of who pays: pending" in case_status(conn, s01)


def test_owner_agrees_to_pay(seeded, s01):
    case = odd_job(s01)
    owner_decides(seeded, review(s01, case), "approved")
    assert (state(seeded, case), payer(seeded, case)) == ("payer_decided", "owner")
    assert notifications(seeded, case)[-1] == ("tenant", "review_approved")
    slots = call(find_slots, s01, case_id=case)["slots"]
    call(book_slot, s01, case_id=case, slot_id=slots[0]["slot_id"], tenant_accepts_cost=False)
    assert state(seeded, case) == "confirmed"


def test_owner_agreeing_to_pay_above_the_threshold_counts_as_approval(seeded, s01):
    case = decided(s01, "boiler_fault", "misuse")  # 280 EUR, tenant pays misuse on c_01
    owner_decides(seeded, review(s01, case), "approved")
    slots = call(find_slots, s01, case_id=case)
    assert "book_slot" in slots["next"]
    call(book_slot, s01, case_id=case, slot_id=slots["slots"][0]["slot_id"],
         tenant_accepts_cost=False)  # fmt: skip
    assert state(seeded, case) == "confirmed"


def test_owner_keeps_the_contract(seeded, s01):
    case, _ = offered(s01)  # a review is allowed after slots were offered too
    owner_decides(seeded, review(s01, case), "rejected")
    assert (state(seeded, case), payer(seeded, case)) == ("payer_decided", "tenant")
    assert notifications(seeded, case)[-1] == ("tenant", "review_rejected")
    with pytest.raises(ToolError, match="already reviewed"):
        review(s01, case)
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):
        assert "Owner review of who pays: rejected" in case_status(conn, s01)


def test_review_refused_paths(seeded, s01):
    owner_case = decided(s01, "boiler_fault", "age")
    with pytest.raises(ToolError, match="does not pay"):
        review(s01, owner_case)
    call(cancel_case, s01, case_id=owner_case)
    with pytest.raises(ToolError, match="full sentence"):
        call(ask_owner_to_review, s01, case_id=odd_job(s01), reason="no")
    reported = call(open_case, s01, category="dripping_tap", description="Gotea el grifo mucho")
    with pytest.raises(ToolError, match="after the payer is decided"):
        review(s01, reported["case_id"])


def test_no_review_once_a_visit_is_booked(seeded, s01):
    case, slots = offered(s01)
    call(book_slot, s01, case_id=case, slot_id=slots[0], tenant_accepts_cost=True)
    call(find_slots, s01, case_id=case)  # rescheduling: back in slots_offered, visit kept
    with pytest.raises(ToolError, match="visit booked"):
        review(s01, case)


def test_the_db_lets_only_the_owner_change_the_payer_and_only_as_decided(seeded, s01):
    case = odd_job(s01)
    approval = review(s01, case)
    with refused("not allowed for agent"), seeded.transaction():
        act_as(seeded, "agent")
        seeded.execute("UPDATE cases SET state = 'payer_decided' WHERE id = %s", (case,))
    # the operator cannot move it while the review is pending
    with refused("follow the owner's decision"), seeded.transaction():
        transition_case(seeded, case, CaseState.payer_decided, Actor.operator, payer="owner")
    owner_decides(seeded, approval, "rejected")
    with refused("fixed once decided"), seeded.transaction():
        act_as(seeded, "operator")
        seeded.execute("UPDATE cases SET payer = 'owner' WHERE id = %s", (case,))


def test_a_review_is_not_a_cost_approval(seeded, s01):
    case = decided(s01, "boiler_fault", "misuse")
    with refused("no pending approval request"), seeded.transaction():
        seeded.execute(
            "INSERT INTO approvals (case_id, owner_id, amount_eur, kind)"
            " SELECT %s, owner_id, 280, 'payer' FROM contracts WHERE id = 'c_01'",
            (case,),
        )
        act_as(seeded, "agent")
        seeded.execute("UPDATE cases SET state = 'slots_offered' WHERE id = %s", (case,))
        seeded.execute("UPDATE cases SET state = 'pending_owner_approval' WHERE id = %s", (case,))


# ---------------------------------------------------------------- operator


def test_operator_sees_and_decides_a_review(seeded, s01):
    client = TestClient(app, base_url="http://localhost")
    case = odd_job(s01)
    approval = review(s01, case)
    (listed,) = client.get("/api/operator/approvals").json()
    assert (listed["id"], listed["kind"], listed["reason"]) == (approval, "payer", REASON)
    page = client.get("/operator").text
    assert "Tenants asking the owner to pay" in page and "Owner pays" in page
    decided_ = client.post(f"/api/operator/approvals/{approval}", json={"decision": "approved"})
    assert decided_.json()["case_state"] == "payer_decided"
    assert client.get("/api/operator/approvals").json() == []


def test_a_review_on_a_cancelled_case_cannot_be_decided(seeded, s01):
    client = TestClient(app, base_url="http://localhost")
    case = odd_job(s01)
    approval = review(s01, case)
    call(cancel_case, s01, case_id=case)
    assert client.get("/api/operator/approvals").json() == []
    response = client.post(f"/api/operator/approvals/{approval}", json={"decision": "approved"})
    assert response.status_code == 409


def test_the_chat_shows_the_owners_answer(seeded, s01):
    client = TestClient(app, base_url="http://localhost")
    case = odd_job(s01)
    approval = review(s01, case)
    public_id = seeded.execute(
        "SELECT public_id FROM conversations WHERE id = %s", (s01.conversation_id,)
    ).fetchone()[0]
    page = client.get(f"/chat/{public_id}").text
    assert "Manitas (trabajo no incluido)" in page
    assert "El propietario está revisando quién paga" in page
    owner_decides(seeded, approval, "approved")
    page = client.get(f"/chat/{public_id}").text
    assert "Revisión del propietario" in page and "paga el propietario" in page


def test_the_reason_for_the_owner_goes_through_the_output_guard(seeded, s01):
    case = odd_job(s01)
    with pytest.raises(ToolError, match="without names"):
        call(ask_owner_to_review, s01, case_id=case,
             reason="Lo dice su vecino, teléfono +34 600 000 301, que es técnico.")  # fmt: skip
    review(s01, case)


def test_the_agent_cannot_request_a_review_on_a_case_the_owner_pays(seeded, s01):
    case = decided(s01, "boiler_fault", "age")
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        connect_agent() as conn,
        tenant_transaction(conn, "t_01", "c_01"),
    ):
        conn.execute(
            "INSERT INTO approvals (case_id, owner_id, amount_eur, kind)"
            " SELECT %s, owner_id, 280, 'payer' FROM contracts WHERE id = 'c_01'",
            (case,),
        )
