"""The reference sequence of steps for a repair case, obeying every DB rule.

Used by tests, eval fixtures and the oracle agent; works on an admin connection (set app.actor)
or inside a tenant transaction as agent_app. Each helper expects an open transaction.
"""

import psycopg

from data.seeds import load_contract_seeds

# tenant -> their (only) contract in the seeds; unknown tenants get c_01, on which they are not.
CONTRACT_OF = {t: s.id for s in load_contract_seeds() for t in s.tenant_ids}


def session(tenant: str) -> tuple[str, str]:
    """(tenant_id, contract_id) as the server-side session would bind them."""
    return tenant, CONTRACT_OF.get(tenant, "c_01")


FREE_SLOT_FOR_CASE = """
    SELECT s.id
    FROM slots s
    JOIN handymen h ON h.id = s.handyman_id
    JOIN cases k ON k.id = %(case)s
    JOIN repair_catalog r ON r.category = k.category
    JOIN contracts c ON c.id = k.contract_id
    JOIN properties p ON p.id = c.property_id
    WHERE s.status = 'free' AND r.required_skill = ANY (h.skills) AND p.zone = ANY (h.zones)
      AND NOT EXISTS (SELECT 1 FROM slot_offers o WHERE o.slot_id = s.id)
    ORDER BY s.id
    LIMIT %(n)s
"""


def act_as(conn: psycopg.Connection, actor: str) -> None:
    conn.execute("SELECT set_config('app.actor', %s, true)", (actor,))


def new_case(
    conn,
    tenant: str,
    contract: str,
    category: str = "dripping_tap",
    conversation_id: int | None = None,
) -> tuple[int, int]:
    """Open a case (in a new conversation unless one is given); returns (conversation, case)."""
    act_as(conn, "agent")
    conv = (
        conversation_id
        or conn.execute(
            "INSERT INTO conversations (tenant_id, contract_id) VALUES (%s, %s) RETURNING id",
            (tenant, contract),
        ).fetchone()[0]
    )
    case = conn.execute(
        "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description)"
        " VALUES (%s, %s, %s, %s, 'test fault') RETURNING id",
        (conv, contract, tenant, category),
    ).fetchone()[0]
    return conv, case


def decide(conn, case: int, payer: str, cause: str | None = "daily_wear") -> None:
    act_as(conn, "agent")
    conn.execute(
        "UPDATE cases SET payer = %s, cause = %s, cause_justification = 'test',"
        " state = 'payer_decided' WHERE id = %s",
        (payer, cause, case),
    )


def offer(conn, case: int, n: int = 1) -> list[int]:
    act_as(conn, "agent")
    slots = [r[0] for r in conn.execute(FREE_SLOT_FOR_CASE, {"case": case, "n": n})]
    assert len(slots) == n, f"not enough free slots for case {case}"
    for slot in slots:
        conn.execute("INSERT INTO slot_offers (case_id, slot_id) VALUES (%s, %s)", (case, slot))
    conn.execute("UPDATE cases SET state = 'slots_offered' WHERE id = %s", (case,))
    return slots


def book(conn, case: int, slot: int) -> int:
    """Confirm a case that needs no approval and book the slot."""
    act_as(conn, "agent")
    conn.execute("UPDATE cases SET state = 'confirmed' WHERE id = %s", (case,))
    return conn.execute(
        "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
        " VALUES (%s, %s, 'ignored', 'confirmed') RETURNING id",
        (case, slot),
    ).fetchone()[0]


def request_approval(conn, case: int, slot: int) -> int:
    """Ask the owner, hold the slot, move the case to pending_owner_approval."""
    act_as(conn, "agent")
    approval = conn.execute(
        "INSERT INTO approvals (case_id, owner_id, amount_eur)"
        " SELECT k.id, c.owner_id, k.estimated_cost_eur FROM cases k"
        " JOIN contracts c ON c.id = k.contract_id WHERE k.id = %s RETURNING id",
        (case,),
    ).fetchone()[0]
    conn.execute("UPDATE cases SET state = 'pending_owner_approval' WHERE id = %s", (case,))
    conn.execute(
        "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
        " VALUES (%s, %s, 'ignored', 'held')",
        (case, slot),
    )
    return approval


def slot_status(conn, slot: int) -> str:
    return conn.execute("SELECT status FROM slots WHERE id = %s", (slot,)).fetchone()[0]


def request_review(conn, case: int, reason: str = "test reason from the tenant") -> int:
    """The tenant disputes paying: ask the owner to review, move to pending_owner_review."""
    act_as(conn, "agent")
    approval = conn.execute(
        "INSERT INTO approvals (case_id, owner_id, amount_eur, kind, reason)"
        " SELECT k.id, c.owner_id, k.estimated_cost_eur, 'payer', %s FROM cases k"
        " JOIN contracts c ON c.id = k.contract_id WHERE k.id = %s RETURNING id",
        (reason, case),
    ).fetchone()[0]
    conn.execute("UPDATE cases SET state = 'pending_owner_review' WHERE id = %s", (case,))
    return approval
