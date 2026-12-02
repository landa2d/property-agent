"""Hand the conversation to a person (SPEC §6.3).

The model must say which kind of case it is, and code checks the one it can: "the contract is
silent or ambiguous" is refused when the contract states the field (rule 2: code decides,
rule 3: preconditions live in tools, D22).
"""

from __future__ import annotations

import psycopg

from agent.interface import Session
from agent.tools import Tool, ToolError
from db.cases import CaseNotFound, transition_case
from db.conversations import escalate as create_escalation
from domain.cases import FINAL_STATES, Actor, CaseState, InvalidTransition
from domain.models import FIELDS
from domain.requests import PERMISSION_FIELDS

KINDS = {
    "contract_silent_or_ambiguous": "the contract does not settle the tenant's question",
    "management_decision": "the tenant asks for something only the management or the owner "
    "can decide: a discount, compensation, an exception, a date the contract does not give, "
    "or disagrees with what the contract says and wants the owner to reconsider (for a repair "
    "case the tenant pays, use ask_owner_to_review instead)",
    "legal_question": "the tenant asks for legal advice",
    "repair_needs_person": "a repair the tools cannot handle: an emergency (flooding, gas, "
    "sparks, danger), no category fits, no technician is available, or the tenant needs "
    "something the repair tools refuse",
}


def escalate(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    kind, field, reason = args["kind"], args.get("field"), args["reason"].strip()
    if len(reason) < 15:
        raise ToolError("Explain the reason in a full sentence for the person who picks it up.")
    if kind == "contract_silent_or_ambiguous" and field:
        row = conn.execute(
            "SELECT t.status, c.number, c.title FROM contract_terms t"
            " LEFT JOIN clauses c ON c.id = t.clause_id"
            " WHERE t.contract_id = %s AND t.field = %s",
            (session.contract_id, field),
        ).fetchone()
        if row and row[0] == "stated":
            raise ToolError(
                f"The contract states {field} in clause {row[1]} ({row[2]}). If that answers "
                "the question, answer from it (a clear no is a complete answer). If the question "
                "is about something this field does not cover (how the rent is updated, leaving "
                "before the end date), escalate again without `field`."
            )
    # Checked after a stated field is refused: then the clause is the answer (D42).
    if field in PERMISSION_FIELDS and kind in ("contract_silent_or_ambiguous",
                                                "management_decision"):  # fmt: skip
        raise ToolError(
            "A pet, subletting or works is the owner's to allow: if the contract leaves it to "
            "the owner or does not settle it, use ask_owner_permission instead. Nothing was sent."
        )
    case_id = args.get("case_id")
    if case_id is not None:
        row = conn.execute(
            "SELECT state FROM cases WHERE id = %s AND tenant_id = %s AND contract_id = %s",
            (case_id, session.tenant_id, session.contract_id),
        ).fetchone()
        if row is None:
            raise ToolError(f"There is no case {case_id} for this tenant.")
        visit = conn.execute(
            "SELECT 1 FROM bookings WHERE case_id = %s AND status <> 'cancelled'", (case_id,)
        ).fetchone()
        state = CaseState(row[0])
        if (
            state == CaseState.escalated
            and conn.execute(
                "SELECT 1 FROM escalations WHERE case_id = %s AND status = 'open'", (case_id,)
            ).fetchone()
        ):
            raise ToolError(
                f"Case {case_id} is already with the management team. Tell the tenant they will "
                "hear back here; nothing new was sent."
            )
        # A case with a visit stays as it is: closing it would cancel the visit without
        # telling anyone (D25). A case waiting for the owner stays too, so the owner's answer
        # still applies (D43 review). The escalation still points at the case.
        waiting = state in (CaseState.pending_owner_approval, CaseState.pending_owner_review)
        if state not in FINAL_STATES and state != CaseState.escalated and not visit and not waiting:
            try:
                transition_case(conn, case_id, CaseState.escalated, Actor.agent)
            except (InvalidTransition, CaseNotFound) as e:
                raise ToolError(str(e)) from e
    else:
        visit = None
    text = f"[{kind}{'/' + field if field else ''}] {reason}"[:1000]
    escalation_id = create_escalation(conn, session.conversation_id, text, case_id)
    if visit:
        return {
            "escalation_id": escalation_id,
            "visit_kept": True,
            "next": "Tell the tenant a person from the management team will reply, and that "
            "their visit still stands.",
        }
    return {
        "escalation_id": escalation_id,
        "next": "Tell the tenant a person from the management team will reply.",
    }


TOOLS = [
    Tool(
        name="escalate",
        description=(
            "Create a ticket that a person on the management team must pick up. Only for "
            "these kinds: "
            + "; ".join(f"{k}: {v}" for k, v in KINDS.items())
            + ". Never call it when the contract answers the question, including when the "
            "answer is a clear no: refusing and citing the clause is a complete answer. "
            "Every call creates work for a person."
        ),
        properties={
            "kind": {"type": "string", "enum": list(KINDS)},
            "field": {
                "type": "string",
                "enum": list(FIELDS),
                "description": "For contract_silent_or_ambiguous: the listed field the "
                "question is about. Leave it out when no listed field covers the question (for "
                "example the yearly rent update or leaving before the end date).",
            },
            "reason": {"type": "string", "description": "Why, in one or two sentences."},
            "case_id": {"type": "integer", "description": "The repair case, if it is about one."},
        },
        required=("kind", "reason"),
        run=escalate,
    ),
]
