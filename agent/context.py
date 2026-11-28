"""Context for one model call, rebuilt from the DB every turn (SPEC §6.2, D7).

Order matters for prompt caching: tools, then the static system prompt (identical for every
tenant), then the contract summary (identical for every turn of a conversation), then the
messages. Nothing volatile goes before the last cached block.
"""

from __future__ import annotations

from pathlib import Path

import psycopg

from agent.interface import Session
from domain.models import FIELDS

SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "system.md").read_text(encoding="utf-8")
HISTORY = 20  # most recent messages sent with each turn


def contract_summary(conn: psycopg.Connection, session: Session) -> str:
    """Field statuses and the clause index of the session's contract; no values."""
    tenant = conn.execute(
        "SELECT name FROM tenants WHERE id = %s", (session.tenant_id,)
    ).fetchone()[0]
    clauses = conn.execute(
        "SELECT id, number, title, supersedes_clause_id FROM clauses"
        " WHERE contract_id = %s ORDER BY position",
        (session.contract_id,),
    ).fetchall()
    terms = dict(
        (field, (status, clause_id))
        for field, status, clause_id in conn.execute(
            "SELECT field, status, clause_id FROM contract_terms WHERE contract_id = %s",
            (session.contract_id,),
        )
    )
    lines = [
        "# This conversation",
        f"Tenant: {tenant}. Contract: {session.contract_id}.",
        "",
        "## Fields (field: status, clause)",
    ]
    for field in FIELDS:
        status, clause_id = terms.get(field, ("not_stated", None))
        lines.append(f"- {field}: {status}" + (f", {clause_id}" if clause_id else ""))
    lines += ["", "## Clauses (id: number, title)"]
    for clause_id, number, title, supersedes in clauses:
        line = f"- {clause_id}: {number}, {title}"
        lines.append(line + (f" (replaces {supersedes})" if supersedes else ""))
    return "\n".join(lines)


def system_blocks(summary: str) -> list[dict]:
    return [
        {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": summary, "cache_control": {"type": "ephemeral"}},
    ]


def history(conn: psycopg.Connection, session: Session) -> list[dict]:
    """The last messages of the conversation, oldest first, roles alternating."""
    rows = conn.execute(
        "SELECT role, content FROM (SELECT id, role, content FROM messages"
        " WHERE conversation_id = %s ORDER BY id DESC LIMIT %s) m ORDER BY id",
        (session.conversation_id, HISTORY),
    ).fetchall()
    messages: list[dict] = []
    for role, content in rows:
        if messages and messages[-1]["role"] == role:  # a turn that failed before replying
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    return messages
