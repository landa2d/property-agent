"""Read-only contract tools: terms with their clause and quote, and full clause text."""

from __future__ import annotations

import psycopg

from agent.interface import Session
from agent.tools import Tool, ToolError
from domain.models import FIELDS

NOT_STATED = (
    "The contract does not state this. Do not answer from law or common practice: escalate."
)
AMBIGUOUS = (
    "The contract is ambiguous on this. Do not pick an interpretation: quote it and escalate."
)


def get_contract_terms(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    fields = list(dict.fromkeys(args["fields"]))
    if not fields:
        raise ToolError("Ask for at least one field.")
    rows = conn.execute(
        "SELECT t.field, t.status, t.value, t.quote, c.id, c.number, c.title"
        " FROM contract_terms t LEFT JOIN clauses c ON c.id = t.clause_id"
        " WHERE t.contract_id = %s AND t.field = ANY(%s)",
        (session.contract_id, fields),
    ).fetchall()
    terms = []
    for field, status, value, quote, clause_id, number, title in rows:
        term: dict = {"field": field, "status": status}
        if status == "stated":
            term["value"] = value
        elif status == "not_stated":
            term["instruction"] = NOT_STATED
        else:
            term["instruction"] = AMBIGUOUS
        if clause_id:
            term["clause"] = {"id": clause_id, "number": number, "title": title}
            term["quote"] = quote
        terms.append(term)
    terms.sort(key=lambda t: FIELDS.index(t["field"]))
    return {"terms": terms}


def get_clause(conn: psycopg.Connection, session: Session, args: dict) -> dict:
    row = conn.execute(
        "SELECT c.id, c.number, c.title, c.text, c.page, c.supersedes_clause_id,"
        " (SELECT n.id FROM clauses n WHERE n.supersedes_clause_id = c.id LIMIT 1)"
        " FROM clauses c WHERE c.id = %s AND c.contract_id = %s",
        (args["clause_id"], session.contract_id),
    ).fetchone()
    if row is None:  # another contract's clause looks exactly like a missing one (RLS)
        raise ToolError(
            f"There is no clause {args['clause_id']!r} in this tenant's contract. "
            "Use a clause id from the contract summary."
        )
    clause_id, number, title, text, page, supersedes, superseded_by = row
    out = {"id": clause_id, "number": number, "title": title, "page": page, "text": text}
    if supersedes:
        out["supersedes"] = supersedes
    if superseded_by:
        out["superseded_by"] = superseded_by
        out["instruction"] = f"Superseded by {superseded_by}: answer from that clause."
    return out


TOOLS = [
    Tool(
        name="get_contract_terms",
        description=(
            "Read terms of the tenant's own contract: for each field, its status (stated, "
            "not_stated, ambiguous), its value, the clause it comes from and a verbatim quote. "
            "Call this before stating any contract term. Annexes are already applied."
        ),
        properties={
            "fields": {
                "type": "array",
                "items": {"type": "string", "enum": list(FIELDS)},
                "description": "Fields to read.",
            }
        },
        required=("fields",),
        run=get_contract_terms,
    ),
    Tool(
        name="get_clause",
        description=(
            "Read the full text of one clause of the tenant's own contract, by its id from "
            "the contract summary. Use it for topics without a field (insurance, supplies, "
            "notices) or to check the exact wording before refusing."
        ),
        properties={"clause_id": {"type": "string", "description": "e.g. c_01_09"}},
        required=("clause_id",),
        run=get_clause,
    ),
]
