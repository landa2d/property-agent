"""Appliances of the flat that are not on the repair list (D34): no price, straight to a person
who arranges it with the owner; every later step is refused (rule 3)."""

import psycopg
import pytest

from agent.tools import ToolError
from agent.tools.repairs import (
    CATALOG,
    ask_owner_to_review,
    find_slots,
    open_case,
    request_owner_approval,
    set_fault_cause,
)
from db.cases import transition_case
from db.session import connect_agent, tenant_transaction
from domain.cases import (
    OWNER_ARRANGED_EXITS,
    TRANSITIONS,
    Actor,
    CaseState,
    InvalidTransition,
    check_transition,
)
from domain.models import Party, RepairCatalogItem
from domain.repairs import approval_required
from evals.reference_flow import new_case, session
from tests.test_repairs import call, session_for, state


@pytest.fixture
def s01(seeded):
    return session_for("t_01", "c_01")


def oven(session) -> dict:
    return call(open_case, session, category="other_appliance", description="El horno no calienta")


def test_an_oven_goes_to_a_person_with_no_price_and_no_cause(seeded, s01):
    result = oven(s01)
    case = result["case_id"]
    assert result["escalated"] and "owner arranges" in result["rule"]
    assert "estimate_eur" not in result and "no price" in result["next"]
    assert state(seeded, case) == "escalated"
    estimate, payer = seeded.execute(
        "SELECT estimated_cost_eur, payer FROM cases WHERE id = %s", (case,)
    ).fetchone()
    assert estimate is None and payer is None
    reason = seeded.execute(
        "SELECT reason FROM escalations WHERE case_id = %s", (case,)
    ).fetchone()[0]
    assert reason.startswith(f"[repair_needs_person] case {case}:")


def test_no_later_step_is_allowed_on_it(seeded, s01):
    case = oven(s01)["case_id"]
    with pytest.raises(ToolError, match="already has its cause decided"):
        call(set_fault_cause, s01, case_id=case, cause="age", justification="Es muy viejo")
    for tool, args in (
        (find_slots, {}),
        (request_owner_approval, {"slot_id": 1}),
        (ask_owner_to_review, {"reason": "Dice que el horno es del piso."}),
    ):
        with pytest.raises(ToolError):
            call(tool, s01, case_id=case, **args)


def test_a_priced_repair_still_follows_the_contract(seeded, s01):
    result = call(open_case, s01, category="fridge", description="La nevera no enfría nada")
    assert result["estimate_eur"] == 190 and "escalated" not in result


def test_the_catalogue_says_which_entries_have_no_price():
    assert "no price" in CATALOG["other_appliance"] and "no price" not in CATALOG["fridge"]
    with pytest.raises(ValueError, match="typical cost"):
        RepairCatalogItem(category="oven", description="x", required_skill="appliances")
    with pytest.raises(ValueError, match="typical cost"):
        RepairCatalogItem(category="oven", description="x", required_skill="appliances",
                          typical_cost_eur=100, owner_arranges=True)  # fmt: skip


def test_the_database_refuses_a_price_on_an_owner_arranged_entry(seeded):
    with pytest.raises(psycopg.errors.CheckViolation), seeded.transaction():
        seeded.execute(
            "UPDATE repair_catalog SET typical_cost_eur = 100 WHERE category = 'other_appliance'"
        )


# ---------------------------------------------- the domain and the DB agree (rule 2, D36)


@pytest.mark.parametrize("to", list(CaseState))
def test_an_owner_arranged_case_can_only_go_to_a_person_or_be_cancelled(to):
    allowed = to in OWNER_ARRANGED_EXITS
    for actor in Actor:
        if actor not in TRANSITIONS.get((CaseState.reported, to), ()):
            continue
        if allowed:
            check_transition(CaseState.reported, to, actor, owner_arranged=True)
        else:
            with pytest.raises(InvalidTransition, match="owner arranges"):
                check_transition(CaseState.reported, to, actor, owner_arranged=True)
    assert {CaseState.escalated, CaseState.cancelled} == OWNER_ARRANGED_EXITS


def test_the_db_refuses_the_booking_path_even_to_sql_as_the_agent(seeded):
    """A bug that skips the domain check still cannot book an unpriced repair (security review)."""
    with seeded.transaction():
        _, case = new_case(seeded, "t_01", "c_01", category="other_appliance")
    with connect_agent() as agent:
        with (
            pytest.raises(psycopg.errors.RaiseException, match="escalated or cancelled"),
            tenant_transaction(agent, *session("t_01")),
        ):
            agent.execute("UPDATE cases SET state = 'payer_decided', payer = 'owner' WHERE id = %s",
                          (case,))  # fmt: skip
        with tenant_transaction(agent, *session("t_01")):
            with pytest.raises(InvalidTransition, match="owner arranges"):
                transition_case(agent, case, CaseState.payer_decided, Actor.agent)
            transition_case(agent, case, CaseState.cancelled, Actor.agent)
    assert state(seeded, case) == "cancelled"


def test_an_owner_paid_repair_with_no_estimate_needs_approval():
    assert approval_required(Party.owner, None, 200)
    assert not approval_required(Party.tenant, None, 200)
