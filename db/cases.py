"""Case state changes. The domain check gives a clear error; the DB trigger enforces it again
and writes `case_transitions`."""

import psycopg

from domain.cases import Actor, CaseState, check_transition


class CaseNotFound(Exception):
    pass


def transition_case(
    conn: psycopg.Connection,
    case_id: int,
    to_state: CaseState,
    actor: Actor,
    payer: str | None = None,
) -> CaseState:
    """Move a case to `to_state`; returns the previous state. Runs in the caller's transaction.

    `payer` changes the payer in the same statement: only the owner's review may (D28).
    """
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        # Outside a transaction the row lock and app.actor would end immediately.
        raise RuntimeError("transition_case must run inside a transaction")
    row = conn.execute(
        "SELECT c.state, r.owner_arranges AND c.estimated_cost_eur IS NULL FROM cases c"
        " JOIN repair_catalog r ON r.category = c.category WHERE c.id = %s FOR UPDATE OF c",
        (case_id,),
    ).fetchone()
    if row is None:  # also the answer when RLS hides another tenant's case
        raise CaseNotFound(f"No case {case_id} for this tenant.")
    from_state = CaseState(row[0])
    check_transition(from_state, to_state, actor, owner_arranged=row[1])
    # Recorded by the trigger for non-agent roles; agent_app is always logged as 'agent'.
    conn.execute("SELECT set_config('app.actor', %s, true)", (str(actor),))
    conn.execute(
        "UPDATE cases SET state = %s, payer = coalesce(%s, payer) WHERE id = %s",
        (str(to_state), payer, case_id),
    )
    return from_state
