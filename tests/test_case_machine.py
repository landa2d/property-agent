"""Case state machine and the business rules the DB enforces (SPEC §5, D13, D14)."""

import itertools

import psycopg
import pytest

from data.seeds import load_reference
from db.cases import CaseNotFound, transition_case
from db.seed import LiveDataError, load_contracts, seed
from db.session import connect_agent, tenant_transaction
from domain.cases import (
    FINAL_STATES,
    TRANSITIONS,
    Actor,
    CaseState,
    InvalidTransition,
    check_transition,
)
from evals.reference_flow import (
    FREE_SLOT_FOR_CASE,
    act_as,
    book,
    decide,
    new_case,
    offer,
    request_approval,
    session,
    slot_status,
)

S, A = CaseState, Actor
RaiseException = psycopg.errors.RaiseException

# ---------------------------------------------------------------- domain table


@pytest.mark.parametrize(("frm", "to", "actor"), list(itertools.product(S, S, A)))
def test_check_transition_matches_table(frm, to, actor):
    if actor in TRANSITIONS.get((frm, to), ()):
        check_transition(frm, to, actor)
    else:
        with pytest.raises(InvalidTransition):
            check_transition(frm, to, actor)


def test_final_states_have_no_exit_and_every_other_state_can_escalate_or_cancel():
    for frm, _ in TRANSITIONS:
        assert frm not in FINAL_STATES
    for state in set(S) - FINAL_STATES:
        for exit_state in (S.escalated, S.cancelled):
            assert {A.agent, A.operator} <= TRANSITIONS[(state, exit_state)]


def test_only_owner_or_operator_decides_an_approval():
    for to in (S.payer_decided, S.closed_rejected):
        assert TRANSITIONS[(S.pending_owner_approval, to)] == {A.owner, A.operator}
    with pytest.raises(InvalidTransition, match="operator or owner"):
        check_transition(S.pending_owner_approval, S.payer_decided, A.agent)


def test_the_owner_is_asked_before_any_slot_is_offered():
    """D39: approval comes right after the payer; a case with slots cannot ask any more."""
    assert (S.payer_decided, S.pending_owner_approval) in TRANSITIONS
    assert (S.slots_offered, S.pending_owner_approval) not in TRANSITIONS
    assert (S.pending_owner_approval, S.confirmed) not in TRANSITIONS


# ---------------------------------------------------------------- database fixtures


@pytest.fixture
def boiler(seeded):
    """t_01 (c_01, threshold 200): boiler fault, catalogue cost 280, owner pays -> approval
    before any slot (D39)."""
    with seeded.transaction():
        _, case = new_case(seeded, "t_01", "c_01", "boiler_fault")
        decide(seeded, case, payer="owner", cause="age")
    return case


@pytest.fixture
def tap(seeded):
    """t_01: dripping tap, cost 60, tenant pays -> no approval needed."""
    with seeded.transaction():
        _, case = new_case(seeded, "t_01", "c_01", "dripping_tap")
        decide(seeded, case, payer="tenant")
        (slot,) = offer(seeded, case)
    return case, slot


def _state(conn, case):
    return conn.execute("SELECT state FROM cases WHERE id = %s", (case,)).fetchone()[0]


# ---------------------------------------------------------------- transition table in the DB


def test_db_states_equal_domain_states(conn):
    rows = dict(conn.execute("SELECT state, is_final FROM case_states").fetchall())
    assert set(rows) == {str(x) for x in S}
    assert {S(k) for k, final in rows.items() if final} == FINAL_STATES


def test_db_table_equals_domain_table(conn):
    rows = conn.execute("SELECT from_state, to_state, actors FROM case_state_transitions")
    db = {(S(f), S(t)): frozenset(A(a) for a in actors) for f, t, actors in rows}
    assert db == TRANSITIONS


def test_creation_is_logged_and_must_start_reported(seeded):
    with seeded.transaction():
        _, case = new_case(seeded, "t_01", "c_01")
    log = seeded.execute(
        "SELECT from_state, to_state, actor FROM case_transitions WHERE case_id = %s", (case,)
    ).fetchall()
    assert log == [(None, "reported", "agent")]
    with pytest.raises(RaiseException, match="start in state reported"), seeded.transaction():
        act_as(seeded, "operator")
        seeded.execute(
            "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description,"
            " state) SELECT conversation_id, contract_id, tenant_id, category, description,"
            " 'confirmed' FROM cases WHERE id = %s",
            (case,),
        )


def test_trigger_rejects_disallowed_transition_for_any_role(seeded, tap):
    case, _ = tap
    with (
        pytest.raises(RaiseException, match="slots_offered -> payer_decided"),
        seeded.transaction(),
    ):
        act_as(seeded, "operator")
        seeded.execute("UPDATE cases SET state = 'payer_decided' WHERE id = %s", (case,))


# ---------------------------------------------------------------- code decides (rule 2)


def test_estimate_comes_from_the_catalogue(seeded):
    with seeded.transaction():
        act_as(seeded, "agent")
        conv = seeded.execute(
            "INSERT INTO conversations (tenant_id, contract_id) VALUES ('t_01', 'c_01')"
            " RETURNING id"
        ).fetchone()[0]
        cost = seeded.execute(
            "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description,"
            " estimated_cost_eur) VALUES (%s, 'c_01', 't_01', 'boiler_fault', 'x', 1)"
            " RETURNING estimated_cost_eur",
            (conv,),
        ).fetchone()[0]
    assert cost == 280


def test_payer_needs_cause_and_is_frozen_once_decided(seeded, boiler):
    case = boiler
    with pytest.raises(RaiseException, match="fixed once decided"), seeded.transaction():
        act_as(seeded, "agent")
        seeded.execute("UPDATE cases SET payer = 'tenant' WHERE id = %s", (case,))
    with seeded.transaction():
        _, other = new_case(seeded, "t_01", "c_01")
    with pytest.raises(RaiseException, match="payer and cause must be set"), seeded.transaction():
        act_as(seeded, "agent")
        seeded.execute("UPDATE cases SET state = 'payer_decided' WHERE id = %s", (other,))


# ---------------------------------------------------------------- approval rule (review finding 2)


@pytest.mark.parametrize("actor", ["agent", "owner", "operator"])
def test_cannot_confirm_above_threshold_without_approval(seeded, boiler, actor):
    case = boiler
    with pytest.raises(RaiseException), seeded.transaction():
        act_as(seeded, actor)
        seeded.execute("UPDATE cases SET state = 'confirmed' WHERE id = %s", (case,))


def test_pending_requires_an_approval_request(seeded, boiler):
    case = boiler
    with pytest.raises(RaiseException, match="no pending approval"), seeded.transaction():
        act_as(seeded, "agent")
        seeded.execute("UPDATE cases SET state = 'pending_owner_approval' WHERE id = %s", (case,))


def test_owner_approval_flow(seeded, boiler):
    case = boiler
    with seeded.transaction():
        approval = request_approval(seeded, case)
    # Not approved yet: even the owner cannot send it on to booking.
    with pytest.raises(RaiseException, match="once the owner approves"), seeded.transaction():
        transition_case(seeded, case, S.payer_decided, A.owner)
    with seeded.transaction():
        seeded.execute(
            "UPDATE approvals SET status = 'approved', decided_at = now() WHERE id = %s",
            (approval,),
        )
        transition_case(seeded, case, S.payer_decided, A.owner)
    with seeded.transaction():
        (slot,) = offer(seeded, case)
        book(seeded, case, slot)
    assert slot_status(seeded, slot) == "booked"
    log = seeded.execute(
        "SELECT to_state, actor FROM case_transitions WHERE case_id = %s ORDER BY id", (case,)
    ).fetchall()
    assert [s for s, _ in log] == [
        "reported", "payer_decided", "pending_owner_approval", "payer_decided",
        "slots_offered", "confirmed",
    ]  # fmt: skip
    assert log[3] == ("payer_decided", "owner")


def test_no_slot_is_ever_held(seeded, boiler, tap):
    """D39: a case waiting for the owner gets no slots, and no booking is ever 'held'."""
    with seeded.transaction():
        request_approval(seeded, boiler)
    with pytest.raises(RaiseException, match="cannot receive slot offers"), seeded.transaction():
        offer(seeded, boiler)
    case, slot = tap
    with pytest.raises(RaiseException, match="no slot is held"), seeded.transaction():
        act_as(seeded, "agent")
        seeded.execute(
            "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
            " VALUES (%s, %s, 'ignored', 'held')",
            (case, slot),
        )


def test_approval_for_less_than_the_estimate_is_not_enough(seeded, boiler):
    case = boiler
    with seeded.transaction():
        approval = request_approval(seeded, case)
        seeded.execute(
            "UPDATE approvals SET status = 'approved', decided_at = now(), amount_eur = 100"
            " WHERE id = %s",
            (approval,),
        )
        transition_case(seeded, case, S.payer_decided, A.owner)
        offer(seeded, case)
    with pytest.raises(RaiseException, match="owner approval required"), seeded.transaction():
        transition_case(seeded, case, S.confirmed, A.agent)


def test_no_approval_needed_when_tenant_pays(seeded, tap):
    case, slot = tap
    with seeded.transaction():
        book(seeded, case, slot)
    assert _state(seeded, case) == "confirmed"
    assert slot_status(seeded, slot) == "booked"


def test_agent_cannot_approve_even_writing_sql(seeded, boiler):
    """A bug that skips check_transition still cannot move a pending approval on."""
    case = boiler
    with seeded.transaction():
        request_approval(seeded, case)
    with connect_agent() as agent:
        with (
            pytest.raises(RaiseException, match="not allowed for agent"),
            tenant_transaction(agent, *session("t_01")),
        ):
            agent.execute("SELECT set_config('app.actor', 'owner', true)")  # forged
            agent.execute("UPDATE cases SET state = 'payer_decided' WHERE id = %s", (case,))
        with tenant_transaction(agent, *session("t_01")):
            transition_case(agent, case, S.cancelled, A.agent)  # allowed for the agent
            actor = agent.execute(
                "SELECT actor FROM case_transitions WHERE case_id = %s ORDER BY id DESC LIMIT 1",
                (case,),
            ).fetchone()[0]
    assert actor == "agent"
    assert _state(seeded, case) == "cancelled"


# ---------------------------------------------------------------- bookings (review finding 3)


def test_booking_needs_an_offered_free_slot(seeded, tap):
    case, offered = tap
    other = seeded.execute(
        "SELECT id FROM slots WHERE status = 'free' AND id <> %s LIMIT 1", (offered,)
    ).fetchone()[0]
    with pytest.raises(RaiseException, match="was not offered"), seeded.transaction():
        book(seeded, case, other)


def test_booking_handyman_is_derived_from_the_slot(seeded, tap):
    case, slot = tap
    with seeded.transaction():
        booking = book(seeded, case, slot)
    handyman, slot_handyman = seeded.execute(
        "SELECT b.handyman_id, s.handyman_id FROM bookings b JOIN slots s ON s.id = b.slot_id"
        " WHERE b.id = %s",
        (booking,),
    ).fetchone()
    assert handyman == slot_handyman != "ignored"


def test_booking_status_must_match_case_state(seeded, tap):
    case, slot = tap
    with pytest.raises(RaiseException, match="needs a confirmed case"), seeded.transaction():
        act_as(seeded, "agent")
        seeded.execute(
            "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
            " VALUES (%s, %s, 'x', 'confirmed')",
            (case, slot),
        )


def test_cannot_offer_wrong_skill_or_booked_slot(seeded, tap):
    case, _ = tap  # dripping tap in chamberi: needs plumbing
    wrong_skill = seeded.execute(
        "SELECT id FROM slots WHERE handyman_id = 'h_03' AND status = 'free' LIMIT 1"
    ).fetchone()[0]  # h_03: electrical/appliances
    booked = seeded.execute("SELECT id FROM slots WHERE status = 'booked' LIMIT 1").fetchone()[0]
    for slot in (wrong_skill, booked):
        with pytest.raises(RaiseException, match="not a free slot"), seeded.transaction():
            seeded.execute(
                "INSERT INTO slot_offers (case_id, slot_id) VALUES (%s, %s)", (case, slot)
            )


def test_cancelling_frees_the_slot_and_no_double_booking(seeded, tap):
    case, slot = tap
    with seeded.transaction():
        book(seeded, case, slot)
    with seeded.transaction():
        _, second = new_case(seeded, "t_01", "c_01")
        decide(seeded, second, payer="tenant")
    with pytest.raises(RaiseException, match="not a free slot"), seeded.transaction():
        seeded.execute("INSERT INTO slot_offers (case_id, slot_id) VALUES (%s, %s)", (second, slot))
    with seeded.transaction():
        act_as(seeded, "agent")
        seeded.execute("UPDATE bookings SET status = 'cancelled' WHERE case_id = %s", (case,))
    assert slot_status(seeded, slot) == "free"


# ---------------------------------------------------------------- transition_case and actors


def test_transition_case_raises_domain_error_before_touching_db(seeded, tap):
    case, _ = tap
    with pytest.raises(InvalidTransition), seeded.transaction():
        transition_case(seeded, case, S.reported, A.agent)


def test_transition_case_requires_a_transaction(seeded, tap):
    case, _ = tap
    with pytest.raises(RuntimeError, match="inside a transaction"):
        transition_case(seeded, case, S.escalated, A.operator)


def test_agent_cannot_transition_another_tenants_case(tap):
    case, _ = tap
    with (
        connect_agent() as agent,
        pytest.raises(CaseNotFound),
        tenant_transaction(agent, *session("t_02")),
    ):
        transition_case(agent, case, S.escalated, A.agent)


# ---------------------------------------------------------------- logs (review finding 5)


@pytest.mark.parametrize("table", ["case_transitions", "agent_events"])
def test_logs_are_append_only_for_admin_too(seeded, tap, table):
    case, _ = tap
    with seeded.transaction():
        seeded.execute(
            "INSERT INTO agent_events (conversation_id, turn, seq, kind)"
            " SELECT conversation_id, 1, 1, 'state_change' FROM cases WHERE id = %s",
            (case,),
        )
    column = "at" if table == "case_transitions" else "created_at"
    for statement in (
        f"UPDATE {table} SET {column} = now()",
        f"DELETE FROM {table}",
        f"TRUNCATE {table} CASCADE",
    ):
        with pytest.raises(RaiseException, match="append-only"), seeded.transaction():
            seeded.execute(statement)


def test_seed_refuses_to_erase_live_data(seeded, tap):
    with pytest.raises(LiveDataError, match="conversation"):
        seed(seeded, load_reference(), load_contracts())
    assert seeded.execute("SELECT count(*) FROM case_transitions").fetchone()[0] > 0


# ---------------------------------------------------------------- re-review findings (D14 N2-N4)


@pytest.mark.parametrize("final", ["cancelled", "escalated"])
def test_closing_a_case_releases_its_slot(seeded, tap, final):
    case, slot = tap
    with seeded.transaction():
        book(seeded, case, slot)
        act_as(seeded, "agent")
        seeded.execute("UPDATE cases SET state = %s WHERE id = %s", (final, case))
    assert slot_status(seeded, slot) == "free"
    assert seeded.execute("SELECT status FROM bookings WHERE case_id = %s", (case,)).fetchone() == (
        "cancelled",
    )


def test_owner_rejection_closes_the_case(seeded, boiler):
    case = boiler
    with seeded.transaction():
        approval = request_approval(seeded, case)
        seeded.execute(
            "UPDATE approvals SET status = 'rejected', decided_at = now() WHERE id = %s",
            (approval,),
        )
        transition_case(seeded, case, S.closed_rejected, A.owner)
    assert _state(seeded, case) == "closed_rejected"


def test_at_most_three_open_cases_per_tenant(seeded):
    with seeded.transaction():
        for _ in range(3):
            new_case(seeded, "t_01", "c_01")
    with pytest.raises(RaiseException, match="3 open repair cases"), seeded.transaction():
        new_case(seeded, "t_01", "c_01")


def test_booking_cannot_be_created_cancelled(seeded, tap):
    case, slot = tap
    with pytest.raises(RaiseException, match="created as cancelled"), seeded.transaction():
        seeded.execute(
            "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
            " VALUES (%s, %s, 'h_05', 'cancelled')",
            (case, slot),
        )


def test_closed_case_cannot_receive_offers(seeded, tap):
    case, _ = tap
    with seeded.transaction():
        act_as(seeded, "agent")
        seeded.execute("UPDATE cases SET state = 'cancelled' WHERE id = %s", (case,))
    slot = seeded.execute(FREE_SLOT_FOR_CASE, {"case": case, "n": 1}).fetchone()[0]
    with pytest.raises(RaiseException, match="cannot receive slot offers"), seeded.transaction():
        seeded.execute("INSERT INTO slot_offers (case_id, slot_id) VALUES (%s, %s)", (case, slot))


def test_reset_flag_allows_wiping_but_not_rewriting_logs(seeded, tap):
    with pytest.raises(RaiseException, match="append-only"), seeded.transaction():
        seeded.execute("SELECT set_config('app.reset_logs', 'on', true)")
        seeded.execute("UPDATE case_transitions SET actor = 'owner'")
