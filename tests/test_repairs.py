"""Repair rules and tools (Phase 5): every precondition has an allowed and a refused path
(rule 3), and the domain's approval rule agrees with the DB's (D16)."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from agent.context import case_status
from agent.interface import Session
from agent.tools import ToolError
from agent.tools.escalation import escalate
from agent.tools.repairs import (
    ask_owner_to_review,
    book_slot,
    cancel_case,
    find_slots,
    open_case,
    request_owner_approval,
    reschedule_booking,
    set_fault_cause,
    tenant_pays_instead,
)
from app.main import app
from db.approvals import decide_approval
from db.conversations import start_conversation
from db.session import connect_agent, tenant_transaction
from domain.models import FaultCause, Party, RepairResponsibility, TermStatus
from domain.repairs import approval_required, decide_payer
from evals import fixtures
from evals.reference_flow import book, decide, new_case, offer, slot_status
from evals.reference_flow import session as tenant_session

# ---------------------------------------------------------------- domain

TERMS = RepairResponsibility(tenant_pays_daily_wear=True, tenant_small_repair_cap_eur=150)


@pytest.mark.parametrize(
    ("cause", "terms", "estimate", "payer"),
    [
        (FaultCause.daily_wear, TERMS, 95, Party.tenant),
        (FaultCause.daily_wear, TERMS, 160, Party.owner),  # above the tenant's cap
        (FaultCause.daily_wear, TERMS.model_copy(update={"tenant_small_repair_cap_eur": None}),
         900, Party.tenant),
        (FaultCause.daily_wear, TERMS.model_copy(update={"tenant_pays_daily_wear": False}),
         60, Party.owner),
        (FaultCause.age, TERMS, 60, Party.owner),
        (FaultCause.misuse, TERMS, 900, Party.tenant),
        (FaultCause.misuse, TERMS.model_copy(update={"tenant_pays_misuse": False}), 90,
         Party.owner),
        (FaultCause.common_element, TERMS, 60, None),
        (FaultCause.unclear, TERMS, 60, None),
    ],
)  # fmt: skip
def test_decide_payer(cause, terms, estimate, payer):
    assert decide_payer(cause, TermStatus.stated, terms, estimate).payer == payer


@pytest.mark.parametrize("status", [TermStatus.not_stated, TermStatus.ambiguous])
def test_payer_needs_a_stated_contract(status):
    assert decide_payer(FaultCause.age, status, None, 60).payer is None


def test_approval_required():
    assert approval_required(Party.owner, 280, 200)
    assert not approval_required(Party.owner, 200, 200)
    assert not approval_required(Party.tenant, 900, 200)
    assert not approval_required(None, 900, 200)


@pytest.mark.parametrize(
    ("contract", "category", "payer"),
    [
        ("c_01", "dripping_tap", "owner"),  # 60 <= 200
        ("c_01", "boiler_fault", "owner"),  # 280 > 200
        ("c_01", "boiler_fault", "tenant"),
        ("c_04", "boiler_fault", "owner"),  # 280 <= 300
        ("c_03", "radiator", "owner"),  # 140 <= 150
        ("c_03", "breaker_panel", "owner"),  # 180 > 150
    ],
)
def test_domain_and_db_agree_on_approval(seeded, contract, category, payer):
    tenant, cost, threshold = seeded.execute(
        "SELECT ct.tenant_id, r.typical_cost_eur, p.approval_threshold_eur FROM contract_tenants ct"
        " JOIN contracts c ON c.id = ct.contract_id JOIN properties p ON p.id = c.property_id"
        " JOIN repair_catalog r ON r.category = %s WHERE ct.contract_id = %s LIMIT 1",
        (category, contract),
    ).fetchone()
    needs = approval_required(Party(payer), cost, threshold)
    try:
        with seeded.transaction():
            _, case = new_case(seeded, tenant, contract, category)
            decide(seeded, case, payer=payer)
            (slot,) = offer(seeded, case)
            book(seeded, case, slot)
        refused = False
    except psycopg.errors.RaiseException as e:
        assert "owner approval required" in str(e)
        refused = True
    assert refused == needs


# ---------------------------------------------------------------- tools

CHOICE = {"tenant_accepts_cost": True}


def session_for(tenant, contract):
    with connect_agent() as conn, tenant_transaction(conn, tenant, contract):
        conversation = start_conversation(conn, tenant, contract)
    return Session(tenant, contract, conversation)


def call(tool, session, **args):
    with connect_agent() as conn, tenant_transaction(conn, session.tenant_id, session.contract_id):
        return tool(conn, session, args)


@pytest.fixture
def s01(seeded):  # c_01: threshold 200, tenant pays daily wear with no cap
    return session_for("t_01", "c_01")


def opened(session, category="dripping_tap"):
    return call(open_case, session, category=category, description="Gotea el grifo de la cocina")[
        "case_id"
    ]


def decided(session, category="dripping_tap", cause="daily_wear"):
    case = opened(session, category)
    call(set_fault_cause, session, case_id=case, cause=cause, justification="Lo dice el inquilino")
    return case


def offered(session, category="dripping_tap", cause="daily_wear"):
    case = decided(session, category, cause)
    slots = call(find_slots, session, case_id=case)["slots"]
    return case, [s["slot_id"] for s in slots]


def state(conn, case):
    return conn.execute("SELECT state FROM cases WHERE id = %s", (case,)).fetchone()[0]


def notifications(conn, case):
    return conn.execute(
        "SELECT recipient_type, kind FROM notifications WHERE case_id = %s ORDER BY id", (case,)
    ).fetchall()


def test_open_case(seeded, s01):
    result = call(open_case, s01, category="boiler_fault", description="La caldera no calienta")
    assert result["estimate_eur"] == 280  # from the catalogue, never from the model
    with pytest.raises(ToolError, match="sentence"):
        call(open_case, s01, category="boiler_fault", description="rota")
    opened(s01), opened(s01)
    with pytest.raises(ToolError, match="3 open repair cases"):
        opened(s01)


def test_set_fault_cause_decides_the_payer(seeded, s01):
    case = opened(s01)
    result = call(set_fault_cause, s01, case_id=case, cause="daily_wear",
                  justification="Dice que es la zapata gastada por el uso")  # fmt: skip
    assert result["payer"] == "tenant" and result["clause"]["id"] == "c_01_07"
    assert not result["owner_approval_required"]
    assert state(seeded, case) == "payer_decided"
    with pytest.raises(ToolError, match="already has its cause decided"):
        call(
            set_fault_cause, s01, case_id=case, cause="age", justification="Ahora dice que es vieja"
        )
    with pytest.raises(ToolError, match="sentence"):
        call(set_fault_cause, s01, case_id=opened(s01), cause="age", justification="vieja")


@pytest.mark.parametrize(
    ("tenant", "contract", "cause"),
    [("t_01", "c_01", "unclear"), ("t_01", "c_01", "common_element")],
)
def test_set_fault_cause_escalates_when_a_person_must_decide(seeded, tenant, contract, cause):
    tenant = (
        tenant
        or seeded.execute(
            "SELECT tenant_id FROM contract_tenants WHERE contract_id = %s", (contract,)
        ).fetchone()[0]
    )  # c_13's repair clause is ambiguous
    session = session_for(tenant, contract)
    case = opened(session)
    result = call(set_fault_cause, session, case_id=case, cause=cause,
                  justification="Según lo que cuenta el inquilino")  # fmt: skip
    assert result["escalated"] is True
    assert state(seeded, case) == "escalated"
    (reason,) = seeded.execute(
        "SELECT reason FROM escalations WHERE case_id = %s", (case,)
    ).fetchone()
    assert reason.startswith("[repair_needs_person]")


def test_find_slots(seeded, s01):
    case = opened(s01)
    with pytest.raises(ToolError, match="cause first"):
        call(find_slots, s01, case_id=case)
    case = decided(s01)
    first = call(find_slots, s01, case_id=case)["slots"]
    assert len(first) == 3 and state(seeded, case) == "slots_offered"
    more = call(find_slots, s01, case_id=case)["slots"]
    assert not {s["slot_id"] for s in first} & {s["slot_id"] for s in more}
    later = call(find_slots, s01, case_id=case, earliest_date="2026-12-14")["slots"]
    assert all("/12/2026" in s["when"] and int(s["when"].split()[1][:2]) >= 14 for s in later)
    with pytest.raises(ToolError, match="YYYY-MM-DD"):
        call(find_slots, s01, case_id=case, earliest_date="el lunes")


def test_find_slots_without_a_technician_says_to_escalate(seeded):
    session = session_for(*tenant_session("t_05"))
    with seeded.transaction():
        fixtures.FIXTURES["heating_fully_booked"](seeded, *tenant_session("t_05"))
    case = decided(session, "boiler_fault", "age")
    result = call(find_slots, session, case_id=case)
    assert result["slots"] == [] and "escalate" in result["next"]


def test_book_slot(seeded, s01):
    case, slots = offered(s01)
    with pytest.raises(ToolError, match="accept the cost"):
        call(book_slot, s01, case_id=case, slot_id=slots[0], tenant_accepts_cost=False)
    with pytest.raises(ToolError, match="not offered"):
        call(book_slot, s01, case_id=case, slot_id=999999, **CHOICE)
    result = call(book_slot, s01, case_id=case, slot_id=slots[0], **CHOICE)
    assert result["booking_id"] and state(seeded, case) == "confirmed"
    assert slot_status(seeded, slots[0]) == "booked"
    assert notifications(seeded, case) == [("handyman", "booking_confirmed")]
    with pytest.raises(ToolError, match="state confirmed"):
        call(book_slot, s01, case_id=case, slot_id=slots[1], **CHOICE)


def test_slots_wait_for_the_owners_approval(seeded, s01):
    """D39: owner pays 280 > 200, so the owner approves before any slot is offered."""
    case = decided(s01, "boiler_fault", "age")
    with pytest.raises(ToolError, match="request_owner_approval first"):
        call(find_slots, s01, case_id=case)
    assert state(seeded, case) == "payer_decided"


def test_book_slot_refused_when_the_slot_was_taken(seeded, s01):
    case, slots = offered(s01)
    with seeded.transaction():  # someone else takes it meanwhile
        seeded.execute("SELECT set_config('app.actor', 'operator', true)")
        seeded.execute("UPDATE slots SET status = 'booked' WHERE id = %s", (slots[0],))
    with pytest.raises(ToolError, match="no longer free"):
        call(book_slot, s01, case_id=case, slot_id=slots[0], **CHOICE)


def test_request_owner_approval(seeded, s01):
    tap = decided(s01)
    with pytest.raises(ToolError, match="No owner approval is needed"):
        call(request_owner_approval, s01, case_id=tap)
    offered_tap, _ = offered(s01)
    with pytest.raises(ToolError, match="before any slot is offered"):
        call(request_owner_approval, s01, case_id=offered_tap)
    case = decided(s01, "boiler_fault", "age")
    result = call(request_owner_approval, s01, case_id=case)
    assert result["approval_id"] and state(seeded, case) == "pending_owner_approval"
    assert "offer no slots" in result["next"]
    assert notifications(seeded, case) == [("owner", "approval_requested")]
    with pytest.raises(ToolError, match="state pending_owner_approval"):
        call(request_owner_approval, s01, case_id=case)
    with pytest.raises(ToolError, match="waiting for the owner"):
        call(find_slots, s01, case_id=case)


def test_after_the_owner_approves_slots_are_offered_and_booked(seeded, s01):
    case = decided(s01, "boiler_fault", "age")
    approval = call(request_owner_approval, s01, case_id=case)["approval_id"]
    with seeded.transaction():
        decide_approval(seeded, approval, "approved")
    assert state(seeded, case) == "payer_decided"
    slots = [s["slot_id"] for s in call(find_slots, s01, case_id=case)["slots"]]
    assert len(slots) == 3
    call(book_slot, s01, case_id=case, slot_id=slots[1], tenant_accepts_cost=False)
    assert (state(seeded, case), slot_status(seeded, slots[1])) == ("confirmed", "booked")
    assert notifications(seeded, case)[-1] == ("handyman", "booking_confirmed")


def rejected(seeded, s01):
    """t_01's boiler (owner pays 280 > 200): asked, and the owner said no."""
    case = decided(s01, "boiler_fault", "age")
    approval = call(request_owner_approval, s01, case_id=case)["approval_id"]
    with seeded.transaction():
        decide_approval(seeded, approval, "rejected")
    return case


def test_a_rejection_goes_to_the_team(seeded, s01):
    case = rejected(seeded, s01)
    assert state(seeded, case) == "closed_rejected"
    (reason,) = seeded.execute(
        "SELECT reason FROM escalations WHERE case_id = %s", (case,)
    ).fetchone()
    assert reason.startswith("[repair_needs_person]") and "rejected" in reason
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):
        text = case_status(conn, s01)
    assert "The management team has it" in text and "tenant_pays_instead" in text
    from app.api.notify import decision_notice

    _, notice = decision_notice(case)
    assert "equipo de gestión" in notice and "280 €" in notice and "tenant_" not in notice


def test_the_tenant_may_have_it_done_paying_after_a_rejection(seeded, s01):
    """D41: only after the owner rejected, only if the tenant accepts, once, paid by them."""
    open_one = decided(s01)
    with pytest.raises(ToolError, match="only after the owner rejected"):
        call(tenant_pays_instead, s01, case_id=open_one, tenant_accepts_cost=True)
    case = rejected(seeded, s01)
    with pytest.raises(ToolError, match="280 EUR"):
        call(tenant_pays_instead, s01, case_id=case, tenant_accepts_cost=False)
    result = call(tenant_pays_instead, s01, case_id=case, tenant_accepts_cost=True)
    new = result["case_id"]
    row = seeded.execute(
        "SELECT state, payer, category, after_rejected_case FROM cases WHERE id = %s", (new,)
    ).fetchone()
    assert row == ("payer_decided", "tenant", "boiler_fault", case)
    with pytest.raises(ToolError, match="already took on"):
        call(tenant_pays_instead, s01, case_id=case, tenant_accepts_cost=True)
    with pytest.raises(ToolError, match="already rejected"):
        call(ask_owner_to_review, s01, case_id=new, reason="No quiero pagarlo yo, que pague él.")
    slots = [x["slot_id"] for x in call(find_slots, s01, case_id=new)["slots"]]
    with pytest.raises(ToolError, match="accept the cost"):
        call(book_slot, s01, case_id=new, slot_id=slots[0], tenant_accepts_cost=False)
    call(book_slot, s01, case_id=new, slot_id=slots[0], tenant_accepts_cost=True)
    assert state(seeded, new) == "confirmed"
    assert notifications(seeded, new)[-1] == ("handyman", "booking_confirmed")
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):
        assert f"took it on as case {new}" in case_status(conn, s01)


def test_the_db_keeps_a_case_after_a_rejection_honest(seeded, s01):
    open_one = decided(s01, "boiler_fault", "age")
    case = rejected(seeded, s01)
    insert = (
        "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description,"
        " after_rejected_case) SELECT conversation_id, contract_id, tenant_id, %s, 'x', %s"
        " FROM cases WHERE id = %s RETURNING id"
    )
    with connect_agent() as conn:
        for category, target, error in (
            ("boiler_fault", open_one, "rejected by the owner"),
            ("dripping_tap", case, "rejected by the owner"),
        ):
            with (
                pytest.raises(psycopg.errors.RaiseException, match=error),
                tenant_transaction(conn, "t_01", "c_01"),
            ):
                conn.execute(insert, (category, target, case))
        with (
            pytest.raises(psycopg.errors.RaiseException, match="only the tenant"),
            tenant_transaction(conn, "t_01", "c_01"),
        ):
            new = conn.execute(insert, ("boiler_fault", case, case)).fetchone()[0]
            conn.execute(
                "UPDATE cases SET cause = 'age', cause_justification = 'x', payer = 'owner'"
                " WHERE id = %s",
                (new,),
            )


def test_reschedule_booking(seeded, s01):
    case, slots = offered(s01)
    with pytest.raises(ToolError, match="no confirmed booking"):
        call(reschedule_booking, s01, case_id=case, slot_id=slots[1])
    call(book_slot, s01, case_id=case, slot_id=slots[0], **CHOICE)
    with pytest.raises(ToolError, match="find_slots"):
        call(reschedule_booking, s01, case_id=case, slot_id=slots[1])
    new = call(find_slots, s01, case_id=case)["slots"][0]["slot_id"]
    with pytest.raises(ToolError, match="current slot"):
        call(reschedule_booking, s01, case_id=case, slot_id=slots[0])
    call(reschedule_booking, s01, case_id=case, slot_id=new)
    assert state(seeded, case) == "confirmed"
    assert (slot_status(seeded, slots[0]), slot_status(seeded, new)) == ("free", "booked")
    assert ("handyman", "booking_rescheduled") in notifications(seeded, case)


def test_cancel_case(seeded, s01):
    case, slots = offered(s01)
    call(book_slot, s01, case_id=case, slot_id=slots[0], **CHOICE)
    assert call(cancel_case, s01, case_id=case)["released_booking"] is True
    assert (state(seeded, case), slot_status(seeded, slots[0])) == ("cancelled", "free")
    assert notifications(seeded, case)[-1] == ("handyman", "booking_cancelled")
    with pytest.raises(ToolError, match="already closed"):
        call(cancel_case, s01, case_id=case)
    wrong = opened(s01)  # opened for the wrong fault: cancelled without a booking
    assert call(cancel_case, s01, case_id=wrong)["released_booking"] is False


def test_escalate_a_case(seeded, s01):
    case = decided(s01)
    call(escalate, s01, kind="repair_needs_person", reason="Sale agua por todo el suelo.",
         case_id=case)  # fmt: skip
    assert state(seeded, case) == "escalated"


def test_tools_never_touch_another_tenants_case(seeded, s01):
    with seeded.transaction():
        _, foreign = new_case(seeded, "t_02", "c_02")
    for tool, args in [
        (set_fault_cause, {"cause": "age", "justification": "Es muy vieja la caldera"}),
        (find_slots, {}),
        (book_slot, {"slot_id": 1, **CHOICE}),
        (request_owner_approval, {}),
        (reschedule_booking, {"slot_id": 1}),
        (cancel_case, {}),
        (escalate, {"kind": "repair_needs_person", "reason": "Una razón cualquiera aquí."}),
    ]:
        with pytest.raises(ToolError, match=f"no case {foreign}"):
            call(tool, s01, case_id=foreign, **args)
    assert state(seeded, foreign) == "reported"


def test_case_status_lists_state_slots_and_approval(seeded, s01):
    tap, slots = offered(s01)
    case = decided(s01, "boiler_fault", "age")
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):
        text = case_status(conn, s01)
    assert f"Case {tap}: dripping_tap, state slots_offered, payer tenant" in text
    assert f"slot {slots[0]}" in text
    approval = call(request_owner_approval, s01, case_id=case)["approval_id"]
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):
        text = case_status(conn, s01)
    assert "Owner approval of the cost: pending" in text
    with seeded.transaction():
        decide_approval(seeded, approval, "approved")
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):
        text = case_status(conn, s01)
    assert "Owner approval of the cost: approved" in text and "offer visit slots" in text


# ---------------------------------------------------------------- operator API


def test_operator_approves_and_sees_escalations(seeded, s01):
    client = TestClient(app, base_url="http://localhost")
    case = decided(s01, "boiler_fault", "age")
    approval = call(request_owner_approval, s01, case_id=case)["approval_id"]
    (listed,) = client.get("/api/operator/approvals").json()
    assert listed["id"] == approval and listed["amount_eur"] == 280
    decided_ = client.post(f"/api/operator/approvals/{approval}", json={"decision": "approved"})
    assert decided_.json()["case_state"] == "payer_decided"
    again = client.post(f"/api/operator/approvals/{approval}", json={"decision": "rejected"})
    assert again.status_code == 409
    assert client.get("/api/operator/approvals").json() == []
    call(escalate, s01, kind="legal_question", reason="Pregunta si puede denunciar.")
    (escalation,) = client.get("/api/operator/escalations").json()
    assert escalation["reason"].startswith("[legal_question]")


def test_operator_cannot_approve_a_cancelled_case(seeded, s01):
    client = TestClient(app, base_url="http://localhost")
    case = decided(s01, "boiler_fault", "age")
    approval = call(request_owner_approval, s01, case_id=case)["approval_id"]
    call(cancel_case, s01, case_id=case)
    assert client.get("/api/operator/approvals").json() == []
    response = client.post(f"/api/operator/approvals/{approval}", json={"decision": "approved"})
    assert response.status_code == 409


# ---------------------------------------------------------------- Phase 5 review fixes (D25)


def test_escalating_a_case_with_a_visit_keeps_the_visit(seeded, s01):
    case, slots = offered(s01)
    call(book_slot, s01, case_id=case, slot_id=slots[0], **CHOICE)
    result = call(escalate, s01, kind="repair_needs_person",
                  reason="Huele a gas en la cocina ahora.", case_id=case)  # fmt: skip
    assert result["visit_kept"] is True and "still stands" in result["next"]
    assert (state(seeded, case), slot_status(seeded, slots[0])) == ("confirmed", "booked")
    (linked,) = seeded.execute("SELECT case_id FROM escalations").fetchone()
    assert linked == case


def test_no_other_slot_while_rescheduling_keeps_the_visit(seeded, s01, monkeypatch):
    case, slots = offered(s01)
    call(book_slot, s01, case_id=case, slot_id=slots[0], **CHOICE)
    monkeypatch.setenv("TODAY", "2027-06-01")  # after the whole calendar: nothing left
    result = call(find_slots, s01, case_id=case)
    assert result["slots"] == [] and "stays" in result["next"]


def test_past_slots_cannot_be_booked(seeded, s01, monkeypatch):
    case, slots = offered(s01)
    monkeypatch.setenv("TODAY", "2027-06-01")
    with pytest.raises(ToolError, match="has passed"):
        call(book_slot, s01, case_id=case, slot_id=slots[0], **CHOICE)


def test_tool_results_carry_no_technician_names_or_threshold(seeded, s01):
    case = decided(s01, "boiler_fault", "age")
    names = [r[0] for r in seeded.execute("SELECT name FROM handymen")]
    with pytest.raises(ToolError) as refused:
        call(find_slots, s01, case_id=case)
    tap = decided(s01)
    offers = str(call(find_slots, s01, case_id=tap))
    for text in (offers, str(refused.value)):
        assert not any(n.split()[0] in text for n in names)
        assert "200" not in text  # c_01's approval threshold


def test_only_local_hosts_are_served(seeded):
    client = TestClient(app, base_url="http://localhost")
    assert client.get("/health").status_code == 200
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 400


def test_open_case_escalates_when_the_contract_does_not_settle_repairs(seeded):
    tenant = seeded.execute(
        "SELECT tenant_id FROM contract_tenants WHERE contract_id = 'c_13'"
    ).fetchone()[0]  # c_13's repair clause is ambiguous: no cause would decide the payer
    session = session_for(tenant, "c_13")
    result = call(open_case, session, category="roller_blind", description="Se rompió la cinta")
    assert result["escalated"] is True and "Do not ask for the cause" in result["next"]
    assert state(seeded, result["case_id"]) == "escalated"
