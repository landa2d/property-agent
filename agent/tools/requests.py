"""Ask the owner to allow something the lease leaves to them (D42).

Code decides whether the owner can be asked (`domain.requests`); the request is a hand-off to a
person (an escalation the team sees) addressed to the owner, who approves or rejects it on the
management screens. The tenant is told the answer in their chat (D38).
"""

from __future__ import annotations

import re

import psycopg

from agent.interface import Session
from agent.output_guard import violations
from agent.tools import Tool, ToolError
from db.conversations import escalate as create_escalation
from domain.models import TermStatus
from domain.requests import PERMISSION_FIELDS, owner_can_be_asked

MAX_REQUEST = 200
# Words, not structure: the text is shown in the system message and the notice (D42 review).
NOT_ALLOWED = re.compile(r"[\x00-\x1f\x7f→«»<>\[\]{}|`]")


def ask_owner_permission(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    field, request = args["field"], " ".join(args["request"].split())
    if NOT_ALLOWED.search(request) or len(request) > MAX_REQUEST:
        raise ToolError(
            f"Write the request as one plain sentence of at most {MAX_REQUEST} characters, "
            "in the tenant's words, without symbols or line breaks."
        )
    if field not in PERMISSION_FIELDS:
        raise ToolError("Only pets, subletting and works are asked of the owner.")
    if len(request) < 15:
        raise ToolError("Write what the tenant asks for in a full sentence, for the owner.")
    if violations(conn, request):  # the owner and the team read it (rule 7)
        raise ToolError(
            "Write the request without names, phone numbers, emails or bank details of anyone."
        )
    status, value, number, title = conn.execute(
        "SELECT t.status, t.value, c.number, c.title FROM contract_terms t"
        " LEFT JOIN clauses c ON c.id = t.clause_id"
        " WHERE t.contract_id = %s AND t.field = %s",
        (session.contract_id, field),
    ).fetchone()
    askable = owner_can_be_asked(field, TermStatus(status), value)
    clause = f"clause {number} ({title})" if number else None
    if not askable.ok:
        raise ToolError(f"{askable.rule} ({clause or 'no clause'}). Nothing was sent.")
    if conn.execute(
        "SELECT 1 FROM owner_requests WHERE tenant_id = %s AND contract_id = %s AND field = %s"
        " AND status = 'pending'",
        (session.tenant_id, session.contract_id, field),
    ).fetchone():
        raise ToolError(
            "The owner already has a pending request from this tenant on this subject. Tell "
            "the tenant it is waiting for the owner's answer; nothing new was sent."
        )
    escalation_id = create_escalation(
        conn, session.conversation_id, f"[owner_permission/{field}] {request}"[:1000]
    )
    request_id = conn.execute(
        "INSERT INTO owner_requests (escalation_id, conversation_id, contract_id, tenant_id,"
        " owner_id, field, request)"
        " SELECT %s, %s, c.id, %s, c.owner_id, %s, %s FROM contracts c WHERE c.id = %s"
        " RETURNING id",
        (escalation_id, session.conversation_id, session.tenant_id, field, request[:1000],
         session.contract_id),
    ).fetchone()[0]  # fmt: skip
    return {
        "request_id": request_id,
        "escalated": True,
        "rule": askable.rule,
        "clause": clause,
        "next": "Tell the tenant you have asked the owner, quoting the clause if there is one, "
        "that nothing is allowed until the owner answers, and that you will tell them the "
        "answer here.",
    }


TOOLS = [
    Tool(
        name="ask_owner_permission",
        description=(
            "Ask the owner to allow something only the owner can allow: a pet, subletting or "
            "more occupants, or works. Use it when the contract requires the owner's consent "
            "for it, or does not settle it; not when the contract plainly says yes or no "
            "(answer and cite it then). Code checks this. The owner answers later and the "
            "tenant is told here. The management team sees it too."
        ),
        properties={
            "field": {"type": "string", "enum": list(PERMISSION_FIELDS)},
            "request": {
                "type": "string",
                "description": "What the tenant asks for, in a few words of their language, "
                "as they would say it: 'tener un gato en el piso', 'subarrendar una habitación "
                "durante un año (serían 2 adultos)'. No names, no clause text.",
            },
        },
        required=("field", "request"),
        run=ask_owner_permission,
    ),
]
