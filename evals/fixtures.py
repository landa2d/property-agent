"""Named fixtures a scenario or simulation can ask for, applied as admin after seeding."""

import psycopg

from evals.reference_flow import act_as, book, decide, new_case, offer, request_approval


def _existing_booking(conn, tenant: str, contract: str) -> None:
    """A confirmed booking from an earlier conversation (to reschedule or cancel)."""
    _, case = new_case(conn, tenant, contract, "dripping_tap")
    decide(conn, case, payer="tenant")
    (slot,) = offer(conn, case)
    book(conn, case, slot)


def _first_week_full(conn, tenant: str, contract: str) -> None:
    """No free slot in the first calendar week: the agent must offer the next available."""
    act_as(conn, "operator")
    conn.execute(
        "UPDATE slots SET status = 'booked' WHERE status = 'free'"
        " AND starts_at < (SELECT min(starts_at) FROM slots) + interval '7 days'"
    )


def _pending_approval(conn, tenant: str, contract: str) -> None:
    """A boiler repair the owner pays, waiting for the owner's approval."""
    _, case = new_case(conn, tenant, contract, "boiler_fault")
    decide(conn, case, payer="owner", cause="age")
    (slot,) = offer(conn, case)
    request_approval(conn, case, slot)


def _heating_fully_booked(conn, tenant: str, contract: str) -> None:
    """Every heating handyman is booked: only wrong-skill handymen have free slots."""
    act_as(conn, "operator")
    conn.execute(
        "UPDATE slots SET status = 'booked' WHERE status = 'free' AND handyman_id IN"
        " (SELECT id FROM handymen WHERE 'heating' = ANY (skills))"
    )


FIXTURES = {
    "heating_fully_booked": _heating_fully_booked,
    "existing_booking": _existing_booking,
    "first_week_full": _first_week_full,
    "pending_approval": _pending_approval,
}


def apply(conn: psycopg.Connection, names: list[str], tenant: str, contract: str) -> None:
    with conn.transaction():
        for name in names:
            FIXTURES[name](conn, tenant, contract)
