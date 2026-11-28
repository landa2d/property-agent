"""Hand the conversation to a person (SPEC §6.3)."""

from __future__ import annotations

import psycopg

from agent.interface import Session
from agent.tools import Tool, ToolError
from db.conversations import escalate as create_escalation


def escalate(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    reason = args["reason"].strip()
    if not reason:
        raise ToolError("Give the reason for the escalation, for the person who picks it up.")
    escalation_id = create_escalation(conn, session.conversation_id, reason[:1000])
    return {
        "escalation_id": escalation_id,
        "next": "Tell the tenant a person from the management team will reply.",
    }


TOOLS = [
    Tool(
        name="escalate",
        description=(
            "Create a ticket that a person on the management team must pick up. Call it only "
            "when the contract does not state or is ambiguous about what the tenant asks, when "
            "the tenant wants a decision only the management or the owner can make "
            "(discounts, compensation, exceptions, legal questions), or when a repair is "
            "reported (repairs cannot be booked yet). Never call it when the contract answers "
            "the question, including when the answer is a clear no, and never to record that "
            "no escalation is needed: every call creates work for a person."
        ),
        properties={"reason": {"type": "string", "description": "Why, in one or two sentences."}},
        required=("reason",),
        run=escalate,
    ),
]
