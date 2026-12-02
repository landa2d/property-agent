"""Resolving what was handed to a person (D43). Admin role, never an agent tool.

The team approves or rejects a hand-off, or passes it to the owner, who approves or rejects
it. A repair case handed over goes on when approved: the team sets who pays and the estimate,
and the case returns to booking. Above the owner's limit only the owner can approve the cost,
so passing it to the owner opens a normal cost approval (D39) that the owner answers on the
case. The DB checks the same (migration 0023).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import psycopg

from domain.cases import Actor, CaseState, check_transition

Action = Literal["approve", "reject", "ask_owner", "owner_approve", "owner_reject"]
ACTIONS = ("approve", "reject", "ask_owner", "owner_approve", "owner_reject")


class HandoffError(ValueError):
    """Shown to the person deciding."""


@dataclass(frozen=True)
class Resolution:
    escalation_id: int
    case_id: int | None
    repair: bool  # a repair case handed over, now going on, to the owner or cancelled
    action: str


def _reopen(conn, case_id: int, to: CaseState, payer: str, estimate: int) -> None:
    check_transition(CaseState.escalated, to, Actor.operator)
    conn.execute("SELECT set_config('app.actor', 'operator', true)")
    conn.execute(
        "UPDATE cases SET state = %s, payer = %s, estimated_cost_eur = %s WHERE id = %s",
        (str(to), payer, estimate, case_id),
    )


def decide(
    conn: psycopg.Connection,
    escalation_id: int,
    action: Action,
    *,
    payer: str | None = None,
    estimate: int | None = None,
) -> Resolution:
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        raise RuntimeError("decide must run inside a transaction")
    if action not in ACTIONS:
        raise HandoffError("Unknown action.")
    row = conn.execute(
        "SELECT case_id, status, decision, owner_asked_at, reason FROM escalations"
        " WHERE id = %s FOR UPDATE",
        (escalation_id,),
    ).fetchone()
    if row is None:
        raise HandoffError("No such hand-off.")
    case_id, status, decision, asked, reason = row
    if reason.startswith("[owner_permission/"):
        raise HandoffError("This is a request to the owner: answer it as the owner (D42).")
    case = None
    if case_id is not None:
        case = conn.execute(
            "SELECT k.state, k.payer, k.estimated_cost_eur, p.approval_threshold_eur, c.owner_id,"
            " r.paid_by_tenant FROM cases k JOIN contracts c ON c.id = k.contract_id"
            " JOIN properties p ON p.id = c.property_id"
            " JOIN repair_catalog r ON r.category = k.category WHERE k.id = %s FOR UPDATE OF k",
            (case_id,),
        ).fetchone()
    repair = case is not None and case[0] == "escalated"
    # A repair case still waiting for the team can be decided even if a reply marked its
    # hand-off resolved: it would otherwise stay with nobody (D43 review).
    if decision is not None or (status != "open" and not repair):
        raise HandoffError("This hand-off is already resolved.")
    if case is not None and not repair and asked is None:
        raise HandoffError(
            f"Case #{case_id} is not waiting for the team (it is {case[0].replace('_', ' ')}): "
            "answer the tenant with a message."
        )

    def record(outcome: str, by: str, **extra) -> None:
        conn.execute(
            "UPDATE escalations SET decision = %s, decided_by = %s, decided_at = now(),"
            " status = 'resolved', payer = %s, estimate_eur = %s WHERE id = %s",
            (outcome, by, extra.get("payer"), extra.get("estimate"), escalation_id),
        )

    if action in ("owner_approve", "owner_reject"):
        if asked is None or repair:
            raise HandoffError("The owner was not asked this; the team decides it first.")
        record("approved" if action == "owner_approve" else "rejected", "owner")
        return Resolution(escalation_id, case_id, False, action)
    if asked is not None:
        raise HandoffError("This is with the owner now: wait for the owner's answer.")

    if action == "reject":
        record("rejected", "team")
        if repair:
            check_transition(CaseState.escalated, CaseState.cancelled, Actor.operator)
            conn.execute("SELECT set_config('app.actor', 'operator', true)")
            conn.execute("UPDATE cases SET state = 'cancelled' WHERE id = %s", (case_id,))
        return Resolution(escalation_id, case_id, repair, action)

    if not repair:
        if action == "approve":
            record("approved", "team")
        else:
            conn.execute(
                "UPDATE escalations SET owner_asked_at = now() WHERE id = %s", (escalation_id,)
            )
        return Resolution(escalation_id, case_id, False, action)

    _, old_payer, old_estimate, threshold, owner_id, paid_service = case
    estimate = old_estimate if old_estimate is not None else estimate
    if estimate is None or not 0 <= estimate <= 100_000:
        raise HandoffError("Give the estimated cost in euros (a whole number).")
    if action == "ask_owner":
        payer = "owner"
    if old_payer is not None and payer != old_payer:
        raise HandoffError(f"Code already decided that the {old_payer} pays this case.")
    if payer not in ("owner", "tenant"):
        raise HandoffError("Say who pays: the owner or the tenant.")
    if paid_service and payer != "tenant":
        raise HandoffError("A paid handyman job is paid by the tenant (D28).")
    if action == "approve":
        if payer == "owner" and estimate > threshold:
            raise HandoffError(
                f"{estimate} € is above what the owner pre-authorised ({threshold} €): only "
                "the owner can approve it. Use “Ask the owner”."
            )
        record("approved", "team", payer=payer, estimate=estimate)
        _reopen(conn, case_id, CaseState.payer_decided, payer, estimate)
        return Resolution(escalation_id, case_id, True, action)
    # ask_owner on a repair: a normal cost approval the owner answers on the case (D39)
    conn.execute(
        "UPDATE escalations SET owner_asked_at = now(), payer = 'owner', estimate_eur = %s"
        " WHERE id = %s",
        (estimate, escalation_id),
    )
    approval = conn.execute(
        "INSERT INTO approvals (case_id, owner_id, amount_eur) VALUES (%s, %s, %s) RETURNING id",
        (case_id, owner_id, estimate),
    ).fetchone()[0]
    _reopen(conn, case_id, CaseState.pending_owner_approval, "owner", estimate)
    conn.execute(
        "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind, payload)"
        " VALUES (%s, 'owner', %s, 'approval_requested', jsonb_build_object('approval_id', %s,"
        " 'amount_eur', %s))",
        (case_id, owner_id, approval, estimate),
    )
    return Resolution(escalation_id, case_id, True, action)
