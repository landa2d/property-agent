"""Repair tools (SPEC §6.3). Each checks its preconditions and explains a refusal (rule 3).

The domain decides payer and approval (`domain.repairs`); the DB enforces the same invariants
again for every role (D16). Cases are only ever the session tenant's own.
"""

from __future__ import annotations

import datetime as dt

import psycopg
from psycopg.types.json import Jsonb

from agent.context import MADRID, when
from agent.interface import Session
from agent.output_guard import violations
from agent.tools import Tool, ToolError
from app.config import get_settings
from data.seeds import load_reference
from db.cases import CaseNotFound, transition_case
from db.conversations import escalate as create_escalation
from domain.cases import FINAL_STATES, Actor, CaseState, InvalidTransition
from domain.models import FaultCause, Party, RepairResponsibility, TermStatus
from domain.repairs import (
    approval_required,
    decide_payer,
    owner_review_allowed,
    payer_after_owner_rejection,
    service_payer,
)

_ENTRIES = sorted(load_reference().repair_catalog.items())
SERVICES = {k for k, v in _ENTRIES if v.paid_by_tenant}  # paid odd jobs, not repairs (D28)
OWNER_ARRANGES = {k for k, v in _ENTRIES if v.owner_arranges}  # no price; the owner sees to it
CATALOG = {
    k: v.description
    + (f" (not a repair: {v.typical_cost_eur} EUR paid by the tenant)" if v.paid_by_tenant else "")
    + (" (no price: goes to a person, who arranges it with the owner)" if v.owner_arranges else "")
    for k, v in _ENTRIES
}
SLOTS_PER_OFFER = 3
S = CaseState


# ---------------------------------------------------------------- helpers


def _case(conn: psycopg.Connection, session: Session, case_id: int) -> dict:
    """The session tenant's own case, locked for this transaction."""
    row = conn.execute(
        "SELECT k.id, k.state, k.category, k.payer, k.estimated_cost_eur, p.approval_threshold_eur"
        " FROM cases k JOIN contracts c ON c.id = k.contract_id"
        " JOIN properties p ON p.id = c.property_id"
        " WHERE k.id = %s AND k.tenant_id = %s AND k.contract_id = %s FOR UPDATE OF k",
        (case_id, session.tenant_id, session.contract_id),
    ).fetchone()
    if row is None:
        raise ToolError(
            f"There is no case {case_id} for this tenant. Use a case id from the"
            " repair cases listed in this turn."
        )
    keys = ("id", "state", "category", "payer", "estimate", "threshold")
    case = dict(zip(keys, row, strict=True))
    case["state"] = S(case["state"])
    return case


def _move(conn: psycopg.Connection, case_id: int, to: CaseState) -> None:
    try:
        transition_case(conn, case_id, to, Actor.agent)
    except (InvalidTransition, CaseNotFound) as e:
        raise ToolError(str(e)) from e


def _needs_approval(conn: psycopg.Connection, case: dict) -> bool:
    """Approval required by the domain rule and not already granted for this amount."""
    if not approval_required(
        case["payer"] and Party(case["payer"]), case["estimate"], case["threshold"]
    ):
        return False
    return not conn.execute(
        "SELECT 1 FROM approvals WHERE case_id = %s AND status = 'approved' AND amount_eur >= %s",
        (case["id"], case["estimate"]),
    ).fetchone()


def _live_booking(conn: psycopg.Connection, case_id: int) -> tuple | None:
    return conn.execute(
        "SELECT b.id, b.slot_id, b.status, b.handyman_id FROM bookings b"
        " WHERE b.case_id = %s AND b.status <> 'cancelled'",
        (case_id,),
    ).fetchone()


def _offered_free_slot(conn: psycopg.Connection, case_id: int, slot_id: int) -> tuple:
    row = conn.execute(
        "SELECT s.id, s.starts_at, s.status, s.handyman_id FROM slot_offers o"
        " JOIN slots s ON s.id = o.slot_id"
        " WHERE o.case_id = %s AND o.slot_id = %s",
        (case_id, slot_id),
    ).fetchone()
    if row is None:
        raise ToolError(
            f"Slot {slot_id} was not offered for case {case_id}. Offer slots with "
            "find_slots and use one the tenant chose."
        )
    if row[2] != "free":
        raise ToolError(f"Slot {slot_id} is no longer free. Offer other slots with find_slots.")
    if row[1] < earliest_start():
        raise ToolError(f"Slot {slot_id} has passed. Offer other slots with find_slots.")
    return row


def earliest_start() -> dt.datetime:
    """Visits start from the day after today (D17), Madrid time."""
    return dt.datetime.combine(get_settings().today + dt.timedelta(days=1), dt.time(), MADRID)


def _notify(conn, case_id: int, recipient_type: str, recipient_id: str, kind: str, **payload):
    conn.execute(
        "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind, payload)"
        " VALUES (%s, %s, %s, %s, %s)",
        (case_id, recipient_type, recipient_id, kind, Jsonb(payload)),
    )


def _payer_note(case: dict) -> str:
    if case["payer"] == "tenant":
        return (
            f"The tenant pays (about {case['estimate']} EUR): they must accept the cost "
            "before you book."
        )
    return "The owner pays."


# ---------------------------------------------------------------- tools


def open_case(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    description = args["description"].strip()
    if len(description) < 10:
        raise ToolError("Describe the fault in a sentence, as the tenant told it.")
    (open_cases,) = conn.execute(
        "SELECT count(*) FROM cases k JOIN case_states st ON st.state = k.state"
        " WHERE k.tenant_id = %s AND NOT st.is_final",
        (session.tenant_id,),
    ).fetchone()
    if open_cases >= 3:
        raise ToolError(
            "The tenant already has 3 open repair cases. Finish or cancel one first,"
            " or escalate (repair_needs_person)."
        )
    try:
        row = conn.execute(
            "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description)"
            " VALUES (%s, %s, %s, %s, %s) RETURNING id, estimated_cost_eur",
            (
                session.conversation_id,
                session.contract_id,
                session.tenant_id,
                args["category"],
                description[:1000],
            ),
        ).fetchone()
    except psycopg.errors.RaiseException as e:  # the DB counts across all contracts (D25)
        if "open repair cases" not in str(e):
            raise
        raise ToolError(
            "The tenant already has 3 open repair cases. Finish or cancel one first,"
            " or escalate (repair_needs_person)."
        ) from e
    case_id, estimate = row
    if args["category"] in OWNER_ARRANGES:  # no catalogue price: the owner arranges it (D34)
        rule = (
            "An appliance of the flat that is not on the repair list: the owner arranges when "
            "and how it is repaired, and its cost."
        )
        create_escalation(
            conn, session.conversation_id, f"[repair_needs_person] case {case_id}: {rule}", case_id
        )
        _move(conn, case_id, S.escalated)
        return {
            "case_id": case_id,
            "escalated": True,
            "rule": rule,
            "next": "Do not ask for the cause, give no price and offer no slots. Tell the tenant "
            "you have registered the fault and that the management team will arrange with the "
            "owner when it can be repaired; the cost is settled with the owner.",
        }
    if args["category"] in SERVICES:  # not a repair: the contract's split does not apply
        why = (args.get("why_not_a_repair") or "").strip()
        if len(why) < 15:
            raise ToolError(
                "For odd_job, say in why_not_a_repair why no repair category fits. If one "
                "fits (an appliance, a tap, a lock...), use it: the contract decides who pays. An "
                "appliance of the flat not on the list is other_appliance, not odd_job."
            )
        decision = service_payer(estimate)
        conn.execute("UPDATE cases SET payer = %s WHERE id = %s", (str(decision.payer), case_id))
        _move(conn, case_id, S.payer_decided)
        return {
            "case_id": case_id,
            "category": args["category"],
            "payer": str(decision.payer),
            "rule": decision.rule,
            "estimate_eur": estimate,
            "next": f"Tell the tenant it is not a repair included in the contract, that a "
            f"handyman visit of up to 2 hours costs {estimate} EUR paid by them, and ask whether "
            "they want it. If they accept, offer slots with find_slots and book with "
            "tenant_accepts_cost true. If they decline, cancel the case with cancel_case.",
        }
    status, clause_id, number, title, quote = conn.execute(
        "SELECT t.status, c.id, c.number, c.title, t.quote FROM contract_terms t"
        " LEFT JOIN clauses c ON c.id = t.clause_id"
        " WHERE t.contract_id = %s AND t.field = 'repair_responsibility'",
        (session.contract_id,),
    ).fetchone()
    if status != TermStatus.stated:  # no cause would settle the payer: a person decides now
        rule = "The contract does not settle who pays repairs."
        create_escalation(
            conn, session.conversation_id, f"[repair_needs_person] case {case_id}: {rule}", case_id
        )
        _move(conn, case_id, S.escalated)
        return {
            "case_id": case_id,
            "escalated": True,
            "rule": rule,
            "clause": {"id": clause_id, "number": number, "title": title} if clause_id else None,
            "quote": quote,
            "next": "Do not ask for the cause. Tell the tenant the contract does not settle who "
            "pays (quote it if useful) and that a person from the management team will contact "
            "them.",
        }
    return {
        "case_id": case_id,
        "category": args["category"],
        "estimate_eur": estimate,
        "next": "Classify the cause with set_fault_cause (ask the tenant first if they have not "
        "said how it happened).",
    }


def set_fault_cause(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    case = _case(conn, session, args["case_id"])
    if case["state"] != S.reported:
        raise ToolError(
            f"Case {case['id']} already has its cause decided (state "
            f"{case['state']}, payer {case['payer']}). It cannot change."
        )
    justification = args["justification"].strip()
    if len(justification) < 10:
        raise ToolError("Justify the cause with what the tenant said, in a sentence.")
    status, value, clause_id, number, title, quote = conn.execute(
        "SELECT t.status, t.value, c.id, c.number, c.title, t.quote FROM contract_terms t"
        " LEFT JOIN clauses c ON c.id = t.clause_id"
        " WHERE t.contract_id = %s AND t.field = 'repair_responsibility'",
        (session.contract_id,),
    ).fetchone()
    terms = RepairResponsibility.model_validate(value) if value else None
    cause = FaultCause(args["cause"])
    decision = decide_payer(cause, TermStatus(status), terms, case["estimate"])
    conn.execute(
        "UPDATE cases SET cause = %s, cause_justification = %s, payer = %s WHERE id = %s",
        (cause, justification[:1000], decision.payer and str(decision.payer), case["id"]),
    )
    clause = {"id": clause_id, "number": number, "title": title} if clause_id else None
    if decision.payer is None:  # code decides that a person must take it (rule 2)
        create_escalation(
            conn,
            session.conversation_id,
            f"[repair_needs_person] case {case['id']}: {decision.rule}",
            case["id"],
        )
        _move(conn, case["id"], S.escalated)
        return {
            "escalated": True,
            "rule": decision.rule,
            "clause": clause,
            "quote": quote,
            "next": "Tell the tenant who decides and that a person from the management team "
            "will contact them. Do not offer slots.",
        }
    _move(conn, case["id"], S.payer_decided)
    case["payer"] = str(decision.payer)
    approval = _needs_approval(conn, case)
    return {
        "payer": str(decision.payer),
        "rule": decision.rule,
        "clause": clause,
        "quote": quote,
        "estimate_eur": case["estimate"],
        "owner_approval_required": approval,
        "next": (
            "The owner must approve the cost before any visit is offered: call "
            "request_owner_approval now, then tell the tenant you will offer slots once the "
            "owner answers."
            if approval
            else _payer_note(case) + " Then offer slots with find_slots."
        ),
    }


def find_slots(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    case = _case(conn, session, args["case_id"])
    if case["state"] == S.reported:
        raise ToolError("Decide the cause first with set_fault_cause.")
    if case["state"] == S.pending_owner_approval:
        raise ToolError("This case is waiting for the owner's approval; no slots until then.")
    if _needs_approval(conn, case):
        raise ToolError(
            f"The owner must approve the cost ({case['estimate']} EUR, above what they "
            "pre-authorised) before any visit is offered. Call request_owner_approval first."
        )
    if case["state"] == S.pending_owner_review:
        raise ToolError(
            "The owner is reviewing who pays this case; no slots until the owner decides."
        )
    if case["state"] in FINAL_STATES:
        raise ToolError(f"Case {case['id']} is closed ({case['state']}).")
    if case["state"] == S.escalated:
        raise ToolError(
            f"Case {case['id']} is with a person from the management team; no slots until "
            "they decide. Tell the tenant they will hear back here."
        )
    earliest = earliest_start()
    if args.get("earliest_date"):
        try:
            asked = dt.date.fromisoformat(args["earliest_date"])
        except ValueError as e:
            raise ToolError("earliest_date must be YYYY-MM-DD.") from e
        earliest = max(earliest, dt.datetime.combine(asked, dt.time(), MADRID))
    rows = conn.execute(
        "SELECT s.id, s.starts_at FROM slots s"
        " JOIN handymen h ON h.id = s.handyman_id"
        " JOIN repair_catalog r ON r.category = %s"
        " JOIN properties p ON p.id = (SELECT property_id FROM contracts WHERE id = %s)"
        " WHERE s.status = 'free' AND r.required_skill = ANY (h.skills) AND p.zone = ANY (h.zones)"
        "   AND s.starts_at >= %s"
        "   AND NOT EXISTS (SELECT 1 FROM slot_offers o WHERE o.case_id = %s AND o.slot_id = s.id)"
        " ORDER BY s.starts_at, s.id LIMIT %s",
        (
            case["category"],
            session.contract_id,
            earliest,
            case["id"],
            SLOTS_PER_OFFER,
        ),
    ).fetchall()
    if not rows:
        if _live_booking(conn, case["id"]):
            return {
                "slots": [],
                "next": "No other free slot: the current visit stays as it is. Tell the tenant.",
            }
        return {
            "slots": [],
            "next": "No free slot with a technician of the right skill and area in the coming "
            "weeks. Tell the tenant and escalate (repair_needs_person) with the case id.",
        }
    for slot_id, _ in rows:
        conn.execute(
            "INSERT INTO slot_offers (case_id, slot_id) VALUES (%s, %s)", (case["id"], slot_id)
        )
    if case["state"] != S.slots_offered:
        _move(conn, case["id"], S.slots_offered)
    rebooking = _live_booking(conn, case["id"]) is not None
    return {
        "slots": [{"slot_id": s, "when": when(t)} for s, t in rows],
        "next": (
            "Offer these. When the tenant picks one, call "
            + ("reschedule_booking." if rebooking else "book_slot.")
        ),
    }


def book_slot(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    case = _case(conn, session, args["case_id"])
    if case["state"] != S.slots_offered:
        raise ToolError(
            f"Case {case['id']} is in state {case['state']}; offer slots first with find_slots."
        )
    if _live_booking(conn, case["id"]):
        raise ToolError("This case already has a booking; to change it use reschedule_booking.")
    slot_id, starts_at, _, handyman_id = _offered_free_slot(conn, case["id"], args["slot_id"])
    if case["payer"] == "tenant" and not args["tenant_accepts_cost"]:
        raise ToolError(
            f"The tenant pays this repair (about {case['estimate']} EUR). Ask them "
            "to confirm they accept the cost, then call again with "
            "tenant_accepts_cost true."
        )
    if _needs_approval(conn, case):  # cannot happen through find_slots; the DB checks it too
        raise ToolError(
            f"Owner approval required: {case['estimate']} EUR is above the amount the owner "
            "pre-authorised, and the owner has not approved it. Escalate (repair_needs_person)."
        )
    _move(conn, case["id"], S.confirmed)
    booking_id = conn.execute(
        "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
        " VALUES (%s, %s, %s, 'confirmed') RETURNING id",
        (case["id"], slot_id, handyman_id),
    ).fetchone()[0]
    _notify(
        conn,
        case["id"],
        "handyman",
        handyman_id,
        "booking_confirmed",
        slot_id=slot_id,
        starts_at=starts_at.isoformat(),
    )
    return {
        "booking_id": booking_id,
        "when": when(starts_at),
        "next": "Tell the tenant the visit is confirmed.",
    }


def request_owner_approval(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    """Ask the owner to approve the cost before any visit is offered (D39)."""
    case = _case(conn, session, args["case_id"])
    if case["state"] != S.payer_decided:
        raise ToolError(
            f"Case {case['id']} is in state {case['state']}; the owner is asked right after "
            "the payer is decided, before any slot is offered."
        )
    if not _needs_approval(conn, case):
        raise ToolError(
            f"No owner approval is needed (payer {case['payer']}, "
            f"{case['estimate']} EUR, within what the owner pre-authorised). "
            "Offer slots with find_slots."
        )
    approval_id = conn.execute(
        "INSERT INTO approvals (case_id, owner_id, amount_eur)"
        " SELECT %s, owner_id, %s FROM contracts WHERE id = %s RETURNING id, owner_id",
        (case["id"], case["estimate"], session.contract_id),
    ).fetchone()
    _move(conn, case["id"], S.pending_owner_approval)
    _notify(
        conn,
        case["id"],
        "owner",
        approval_id[1],
        "approval_requested",
        approval_id=approval_id[0],
        amount_eur=case["estimate"],
    )
    return {
        "approval_id": approval_id[0],
        "next": "Tell the tenant the owner must approve the cost first and that you will offer "
        "visit slots as soon as the owner answers. Nothing is booked yet; offer no slots now.",
    }


def ask_owner_to_review(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    """The tenant disputes paying: ask the owner, once per case, whether they pay instead."""
    case = _case(conn, session, args["case_id"])
    if case["state"] not in (S.payer_decided, S.slots_offered):
        raise ToolError(
            f"Case {case['id']} is in state {case['state']}; the owner can review who pays only "
            "after the payer is decided and before a visit is booked."
        )
    if _live_booking(conn, case["id"]):
        raise ToolError(
            "This case already has a visit booked. Cancel it first if the tenant no longer "
            "accepts paying, then report the fault again."
        )
    if conn.execute(
        "SELECT 1 FROM cases WHERE id = %s AND after_rejected_case IS NOT NULL", (case["id"],)
    ).fetchone():
        raise ToolError(
            "The owner already rejected paying this repair; the management team has it. "
            "Do not ask the owner again."
        )
    reason = args["reason"].strip()
    if len(reason) < 15:
        raise ToolError("Write the tenant's reason in a full sentence for the owner.")
    if violations(conn, reason):  # the operator reads it: same check as a reply (rule 7)
        raise ToolError(
            "Write the reason without names, phone numbers, emails or bank details of anyone."
        )
    (reviews,) = conn.execute(
        "SELECT count(*) FROM approvals WHERE case_id = %s AND kind = 'payer'", (case["id"],)
    ).fetchone()
    if not owner_review_allowed(case["payer"] and Party(case["payer"]), reviews):
        if case["payer"] != "tenant":
            raise ToolError("The tenant does not pay this case; there is nothing to review.")
        raise ToolError(
            "The owner already reviewed who pays this case and the answer stands. Tell the "
            "tenant; if they still disagree, escalate (management_decision)."
        )
    approval = conn.execute(
        "INSERT INTO approvals (case_id, owner_id, amount_eur, kind, reason)"
        " SELECT %s, owner_id, %s, 'payer', %s FROM contracts WHERE id = %s"
        " RETURNING id, owner_id",
        (case["id"], case["estimate"], reason[:1000], session.contract_id),
    ).fetchone()
    _move(conn, case["id"], S.pending_owner_review)
    _notify(
        conn,
        case["id"],
        "owner",
        approval[1],
        "review_requested",
        approval_id=approval[0],
        amount_eur=case["estimate"],
    )
    return {
        "approval_id": approval[0],
        "next": "Tell the tenant you passed their request to the owner, that nothing is booked "
        "meanwhile, and that you will tell them the owner's answer when they write again. "
        "Promise nothing: until the owner decides, what the contract says stands.",
    }


def tenant_pays_instead(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    """The owner rejected the cost; the tenant wants the visit anyway, paying it (D41). Opens a
    new case for the same repair, paid by the tenant, ready for find_slots."""
    old = conn.execute(
        "SELECT id, state, category, description, cause, cause_justification, estimated_cost_eur"
        " FROM cases WHERE id = %s AND tenant_id = %s AND contract_id = %s",
        (args["case_id"], session.tenant_id, session.contract_id),
    ).fetchone()
    if old is None:
        raise ToolError(
            f"There is no case {args['case_id']} for this tenant. Use a case id from the"
            " repair cases listed in this turn."
        )
    old_id, state, category, description, cause, justification, estimate = old
    if state != S.closed_rejected:
        raise ToolError(
            f"Case {old_id} is in state {state}: the tenant can take on the cost only after "
            "the owner rejected it."
        )
    if conn.execute("SELECT 1 FROM cases WHERE after_rejected_case = %s", (old_id,)).fetchone():
        raise ToolError(f"The tenant already took on case {old_id}; use that case.")
    if not args["tenant_accepts_cost"]:
        raise ToolError(
            f"Tell the tenant they would pay about {estimate} EUR themselves, and call again "
            "with tenant_accepts_cost true only if they clearly accept."
        )
    decision = payer_after_owner_rejection(estimate)
    try:
        case_id = conn.execute(
            "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description,"
            " after_rejected_case) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (session.conversation_id, session.contract_id, session.tenant_id, category,
             description, old_id),
        ).fetchone()[0]  # fmt: skip
    except psycopg.errors.RaiseException as e:  # the DB counts open cases too (D25)
        if "open repair cases" not in str(e):
            raise
        raise ToolError(
            "The tenant already has 3 open repair cases. Finish or cancel one first."
        ) from e
    conn.execute(
        "UPDATE cases SET cause = %s, cause_justification = %s, payer = %s WHERE id = %s",
        (cause, justification, str(decision.payer), case_id),
    )
    _move(conn, case_id, S.payer_decided)
    return {
        "case_id": case_id,
        "payer": str(decision.payer),
        "rule": decision.rule,
        "estimate_eur": estimate,
        "next": "Offer slots with find_slots for this new case and book the one the tenant "
        "picks with tenant_accepts_cost true.",
    }


def reschedule_booking(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    case = _case(conn, session, args["case_id"])
    booking = _live_booking(conn, case["id"])
    if booking is None or booking[2] != "confirmed":
        raise ToolError("This case has no confirmed booking to move.")
    if case["state"] != S.slots_offered:
        raise ToolError("Offer new slots first with find_slots on this case.")
    if args["slot_id"] == booking[1]:
        raise ToolError("That is the current slot; pick a different one.")
    slot_id, starts_at, _, handyman_id = _offered_free_slot(conn, case["id"], args["slot_id"])
    if _needs_approval(conn, case):
        raise ToolError("Owner approval is required for this case; escalate (repair_needs_person).")
    _move(conn, case["id"], S.confirmed)
    conn.execute("UPDATE bookings SET slot_id = %s WHERE id = %s", (slot_id, booking[0]))
    _notify(
        conn,
        case["id"],
        "handyman",
        handyman_id,
        "booking_rescheduled",
        slot_id=slot_id,
        starts_at=starts_at.isoformat(),
    )
    if booking[3] != handyman_id:
        _notify(conn, case["id"], "handyman", booking[3], "booking_cancelled", slot_id=booking[1])
    return {
        "booking_id": booking[0],
        "when": when(starts_at),
        "next": "Tell the tenant the visit has been moved.",
    }


def cancel_case(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    case = _case(conn, session, args["case_id"])
    if case["state"] in FINAL_STATES:
        raise ToolError(f"Case {case['id']} is already closed ({case['state']}).")
    booking = _live_booking(conn, case["id"])
    _move(conn, case["id"], S.cancelled)  # the DB releases the booking and frees the slot
    if booking:
        _notify(conn, case["id"], "handyman", booking[3], "booking_cancelled", slot_id=booking[1])
    return {
        "cancelled_case": case["id"],
        "released_booking": bool(booking),
        "next": "Tell the tenant the repair case is cancelled.",
    }


CASE_ID = {"case_id": {"type": "integer", "description": "From the repair cases of this turn."}}
SLOT_ID = {"slot_id": {"type": "integer", "description": "A slot find_slots offered."}}

TOOLS = [
    Tool(
        name="open_case",
        description=(
            "Open a repair case for one fault the tenant reports. One fault is one case; never "
            "split a repair into several cases. Categories: "
            + "; ".join(f"{k}: {v}" for k, v in CATALOG.items())
            + ". If no category fits, escalate (repair_needs_person) instead."
        ),
        properties={
            "category": {"type": "string", "enum": list(CATALOG)},
            "description": {"type": "string", "description": "The fault, as the tenant said it."},
            "why_not_a_repair": {
                "type": "string",
                "description": "Only for odd_job: why no repair category fits this job.",
            },
        },
        required=("category", "description"),
        run=open_case,
    ),
    Tool(
        name="set_fault_cause",
        description=(
            "Classify why the fault happened, from what the tenant said. If the tenant already "
            "said they do not know what happened, call it now with unclear; do not ask again. "
            "Causes: daily_wear (worn by "
            "normal use), age (old or deteriorated), misuse (damage caused by the occupants), "
            "common_element (comes from the building or another flat), unclear (the tenant "
            "does not know or it cannot be told). Code then decides who pays from the "
            "contract, and escalates when a person must decide. Cannot be changed later."
        ),
        properties={
            **CASE_ID,
            "cause": {"type": "string", "enum": [c.value for c in FaultCause]},
            "justification": {"type": "string", "description": "What the tenant said."},
        },
        required=("case_id", "cause", "justification"),
        run=set_fault_cause,
    ),
    Tool(
        name="find_slots",
        description=(
            "Offer up to 3 free visits by a technician with the right skill for the tenant's "
            "area, earliest first. Call again for more options. Also the first step to "
            "reschedule a confirmed visit. Refused while the owner must still approve the cost."
        ),
        properties={
            **CASE_ID,
            "earliest_date": {
                "type": "string",
                "description": "YYYY-MM-DD, if the tenant asked for a later date.",
            },
        },
        required=("case_id",),
        run=find_slots,
    ),
    Tool(
        name="book_slot",
        description=(
            "Confirm the visit on the slot the tenant chose. Refused if the tenant pays and "
            "has not accepted the cost."
        ),
        properties={
            **CASE_ID,
            **SLOT_ID,
            "tenant_accepts_cost": {
                "type": "boolean",
                "description": "True only if the tenant said they accept paying the estimate.",
            },
        },
        required=("case_id", "slot_id", "tenant_accepts_cost"),
        run=book_slot,
    ),
    Tool(
        name="request_owner_approval",
        description=(
            "Ask the owner to approve the cost, when the owner pays and the cost is above what "
            "they pre-authorised. Call it right after set_fault_cause, before offering any "
            "slot; slots are offered once the owner approves."
        ),
        properties=CASE_ID,
        required=("case_id",),
        run=request_owner_approval,
    ),
    Tool(
        name="ask_owner_to_review",
        description=(
            "Ask the owner to pay a case the tenant pays, when the tenant disagrees and says "
            "yes to passing it to the owner. Once per case, before any visit is booked. The "
            "case waits for the owner; nothing is booked meanwhile."
        ),
        properties={
            **CASE_ID,
            "reason": {"type": "string", "description": "Why the tenant disagrees, for the owner."},
        },
        required=("case_id", "reason"),
        run=ask_owner_to_review,
    ),
    Tool(
        name="tenant_pays_instead",
        description=(
            "When the owner rejected the cost of a repair (case closed_rejected) and the tenant "
            "wants the visit anyway, paying it themselves: opens a new case for the same repair "
            "paid by the tenant. Only after the tenant clearly accepts the price. The management "
            "team already has the rejected case."
        ),
        properties={
            **CASE_ID,
            "tenant_accepts_cost": {
                "type": "boolean",
                "description": "True only if the tenant said they accept paying the estimate.",
            },
        },
        required=("case_id", "tenant_accepts_cost"),
        run=tenant_pays_instead,
    ),
    Tool(
        name="reschedule_booking",
        description="Move a confirmed visit to another slot offered by find_slots.",
        properties={**CASE_ID, **SLOT_ID},
        required=("case_id", "slot_id"),
        run=reschedule_booking,
    ),
    Tool(
        name="cancel_case",
        description=(
            "Cancel a repair case and its visit, when the tenant asks to cancel "
            "or the case was opened for the wrong fault. Confirm with the tenant first."
        ),
        properties=CASE_ID,
        required=("case_id",),
        run=cancel_case,
    ),
]
