"""Case state machine: domain table, DB table and DB trigger agree (SPEC §5, D13)."""

import itertools

import psycopg
import pytest

from data.seeds import load_reference
from db.cases import CaseNotFound, transition_case
from db.migrate import migrate
from db.seed import load_contracts, seed
from db.session import connect_agent, tenant_transaction
from domain.cases import (
    FINAL_STATES,
    TRANSITIONS,
    Actor,
    CaseState,
    InvalidTransition,
    check_transition,
)

S, A = CaseState, Actor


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
    for to in (S.confirmed, S.closed_rejected):
        assert TRANSITIONS[(S.pending_owner_approval, to)] == {A.owner, A.operator}
    with pytest.raises(InvalidTransition, match="operator or owner"):
        check_transition(S.pending_owner_approval, S.confirmed, A.agent)


def test_happy_paths_are_allowed():
    paths = [
        [S.reported, S.payer_decided, S.slots_offered, S.confirmed],
        [S.reported, S.payer_decided, S.slots_offered, S.pending_owner_approval, S.confirmed],
    ]
    for path in paths:
        for frm, to in itertools.pairwise(path):
            actor = A.owner if frm == S.pending_owner_approval else A.agent
            check_transition(frm, to, actor)


# ---------------------------------------------------------------- database


@pytest.fixture
def case(conn):
    """A fresh case for t_01, created by the admin role."""
    migrate(conn)
    seed(conn, load_reference(), load_contracts())
    with conn.transaction():
        conv = conn.execute(
            "INSERT INTO conversations (tenant_id, contract_id)"
            " VALUES ('t_01', 'c_01') RETURNING id"
        ).fetchone()[0]
        return conn.execute(
            "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description)"
            " VALUES (%s, 'c_01', 't_01', 'boiler_fault', 'no hot water') RETURNING id",
            (conv,),
        ).fetchone()[0]


def _set_state(conn, case_id, state):
    """Move a case forward as the admin role, acting as the agent would."""
    conn.execute("SELECT set_config('app.actor', 'agent', true)")
    conn.execute("UPDATE cases SET state = %s WHERE id = %s", (state, case_id))


def test_db_table_equals_domain_table(conn):
    migrate(conn)
    rows = conn.execute("SELECT from_state, to_state, actors FROM case_state_transitions")
    db = {(S(f), S(t)): frozenset(A(a) for a in actors) for f, t, actors in rows}
    assert db == TRANSITIONS


def test_creation_is_logged_and_must_start_reported(conn, case):
    log = conn.execute(
        "SELECT from_state, to_state, actor FROM case_transitions WHERE case_id = %s", (case,)
    ).fetchall()
    assert log == [(None, "reported", "operator")]
    with (
        pytest.raises(psycopg.errors.RaiseException, match="start in state reported"),
        conn.transaction(),
    ):
        conn.execute(
            "INSERT INTO cases (conversation_id, contract_id, tenant_id, category,"
            " description, state) SELECT conversation_id, contract_id, tenant_id, category,"
            " description, 'confirmed' FROM cases WHERE id = %s",
            (case,),
        )


def test_trigger_rejects_disallowed_transition_for_any_role(conn, case):
    with (
        pytest.raises(psycopg.errors.RaiseException, match="reported -> confirmed"),
        conn.transaction(),
    ):
        conn.execute("UPDATE cases SET state = 'confirmed' WHERE id = %s", (case,))


def test_transition_case_logs_actor(conn, case):
    with conn.transaction():
        transition_case(conn, case, S.payer_decided, A.agent)
        transition_case(conn, case, S.slots_offered, A.agent)
        transition_case(conn, case, S.pending_owner_approval, A.agent)
        transition_case(conn, case, S.confirmed, A.owner)
    log = conn.execute(
        "SELECT to_state, actor FROM case_transitions WHERE case_id = %s ORDER BY id", (case,)
    ).fetchall()
    assert log[-1] == ("confirmed", "owner")


def test_transition_case_raises_domain_error_before_touching_db(conn, case):
    with pytest.raises(InvalidTransition), conn.transaction():
        transition_case(conn, case, S.confirmed, A.agent)


def test_agent_cannot_approve_even_bypassing_domain_check(conn, case):
    """A bug that skips check_transition still cannot confirm a pending approval."""
    with conn.transaction():
        for state in (S.payer_decided, S.slots_offered, S.pending_owner_approval):
            _set_state(conn, case, state)
    with connect_agent() as agent:
        with (
            pytest.raises(psycopg.errors.RaiseException, match="not allowed for agent"),
            tenant_transaction(agent, "t_01"),
        ):
            agent.execute("SELECT set_config('app.actor', 'owner', true)")  # forged
            agent.execute("UPDATE cases SET state = 'confirmed' WHERE id = %s", (case,))
        with tenant_transaction(agent, "t_01"):
            transition_case(agent, case, S.cancelled, A.agent)  # allowed for the agent
            actor = agent.execute(
                "SELECT actor FROM case_transitions WHERE case_id = %s ORDER BY id DESC LIMIT 1",
                (case,),
            ).fetchone()[0]
            assert actor == "agent"


def test_agent_cannot_transition_another_tenants_case(conn, case):
    with (
        connect_agent() as agent,
        pytest.raises(CaseNotFound),
        tenant_transaction(agent, "t_02"),
    ):
        transition_case(agent, case, S.escalated, A.agent)


@pytest.mark.parametrize("table", ["case_transitions", "agent_events"])
def test_logs_are_append_only_even_for_admin(conn, case, table):
    with conn.transaction():
        conn.execute(
            "INSERT INTO agent_events (conversation_id, turn, seq, kind)"
            " SELECT conversation_id, 1, 1, 'state_change' FROM cases WHERE id = %s",
            (case,),
        )
    column = "at" if table == "case_transitions" else "created_at"
    for statement in (f"UPDATE {table} SET {column} = now()", f"DELETE FROM {table}"):
        with (
            pytest.raises(psycopg.errors.RaiseException, match="append-only"),
            conn.transaction(),
        ):
            conn.execute(statement)


def test_no_double_booking(conn, case):
    slot, handyman = conn.execute("SELECT id, handyman_id FROM slots LIMIT 1").fetchone()
    with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
        for _ in range(2):
            conn.execute(
                "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
                " VALUES (%s, %s, %s, 'held')",
                (case, slot, handyman),
            )
