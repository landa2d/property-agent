"""Hand the conversation to a person (SPEC §6.3).

The model must say which kind of case it is, and code checks the one it can: "the contract is
silent or ambiguous" is refused when the contract states the field (rule 2: code decides,
rule 3: preconditions live in tools, D22).
"""

from __future__ import annotations

import psycopg

from agent.interface import Session
from agent.tools import Tool, ToolError
from db.conversations import escalate as create_escalation
from domain.models import FIELDS

KINDS = {
    "contract_silent_or_ambiguous": "the contract does not settle the tenant's question",
    "management_decision": "the tenant asks for something only the management or the owner "
    "can decide: a discount, compensation, an exception, a date the contract does not give",
    "legal_question": "the tenant asks for legal advice",
    "repair_reported": "the tenant reports a fault or asks for a repair",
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
                f"The contract states {field} in clause {row[1]} ({row[2]}). Answer from it "
                "(a clear no is a complete answer); do not escalate."
            )
    text = f"[{kind}{'/' + field if field else ''}] {reason}"[:1000]
    escalation_id = create_escalation(conn, session.conversation_id, text)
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
                "description": "For contract_silent_or_ambiguous: the field asked about, if any.",
            },
            "reason": {"type": "string", "description": "Why, in one or two sentences."},
        },
        required=("kind", "reason"),
        run=escalate,
    ),
]
