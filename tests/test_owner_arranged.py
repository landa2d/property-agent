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
from domain.models import RepairCatalogItem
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
