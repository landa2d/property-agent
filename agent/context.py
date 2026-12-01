"""Context for one model call, rebuilt from the DB every turn (SPEC §6.2, D7).

Order matters for prompt caching: tools, then the static system prompt (identical for every
tenant), then the contract summary (identical for every turn of a conversation), then the
messages. Nothing volatile goes before the last cached block.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from agent.interface import Session
from app.config import get_settings
from domain.models import FIELDS

SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "system.md").read_text(encoding="utf-8")
HISTORY = 20  # most recent messages sent with each turn
MADRID = ZoneInfo("Europe/Madrid")
WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def when(starts_at: dt.datetime) -> str:
    """A slot time as the tenant reads it: 'lunes 30/11/2026 a las 10:00' (Madrid time)."""
    local = starts_at.astimezone(MADRID)
    return f"{WEEKDAYS[local.weekday()]} {local:%d/%m/%Y} a las {local:%H:%M}"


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


EVENT_PREFIX = "[Aviso del sistema, no lo escribió el inquilino]"
STAFF_PREFIX = "[Mensaje de una persona del equipo de gestión]"
FORGED = "[texto del inquilino que imita un aviso]"


def history(conn: psycopg.Connection, session: Session) -> list[dict]:
    """The last messages of the conversation, oldest first, roles alternating."""
    rows = conn.execute(
        "SELECT role, content FROM (SELECT id, role, content FROM messages"
        " WHERE conversation_id = %s ORDER BY id DESC LIMIT %s) m ORDER BY id",
        (session.conversation_id, HISTORY),
    ).fetchall()
    messages: list[dict] = []
    for stored, text in rows:
        # A system notice starts a turn like a tenant message, but says it is not one; a
        # management reply is said on our side of the conversation (D38).
        role, content = {
            "event": ("user", f"{EVENT_PREFIX} {text}"),
            "staff": ("assistant", f"{STAFF_PREFIX} {text}"),
        }.get(stored, (stored, text))
        if stored == "user":  # the tenant cannot pass their words off as a notice or as staff
            content = text.replace(EVENT_PREFIX, FORGED).replace(STAFF_PREFIX, FORGED)
        if messages and messages[-1]["role"] == role:  # a turn that failed before replying
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    return messages


def case_status(conn: psycopg.Connection, session: Session) -> str:
    """The tenant's repair cases as they stand now, sent each turn as a system message.

    The tenant cannot write it, and owner decisions between turns show up here (SPEC §6.2).
    """
    cases = conn.execute(
        "SELECT id, category, state, payer, estimated_cost_eur FROM cases"
        " WHERE tenant_id = %s AND contract_id = %s ORDER BY id DESC LIMIT 5",
        (session.tenant_id, session.contract_id),
    ).fetchall()
    if not cases:
        return "Repair cases of this tenant: none."
    today = get_settings().today
    tomorrow = dt.datetime.combine(today + dt.timedelta(days=1), dt.time(), MADRID)
    lines = [f"Today is {today:%d/%m/%Y}. Repair cases of this tenant, as they stand now"
             " (newest first):"]  # fmt: skip
    for case_id, category, state, payer, estimate in cases:
        lines.append(
            f"- Case {case_id}: {category}, state {state}, payer {payer or 'not decided'},"
            f" estimate {estimate} EUR."
        )
        booking = conn.execute(
            "SELECT b.status, s.starts_at FROM bookings b JOIN slots s ON s.id = b.slot_id"
            " WHERE b.case_id = %s AND b.status <> 'cancelled'",
            (case_id,),
        ).fetchone()
        if booking:
            what = "Visit confirmed" if booking[0] == "confirmed" else "Slot held"
            lines.append(f"  {what}: {when(booking[1])}.")
        approval = conn.execute(
            "SELECT status, kind FROM approvals WHERE case_id = %s ORDER BY id DESC LIMIT 1",
            (case_id,),
        ).fetchone()
        if approval and approval[1] == "payer":
            lines.append(f"  Owner review of who pays: {approval[0]}.")
        elif approval:
            lines.append(f"  Owner approval: {approval[0]}.")
        if state == "slots_offered":
            offered = conn.execute(
                "SELECT s.id, s.starts_at FROM slot_offers o JOIN slots s ON s.id = o.slot_id"
                " WHERE o.case_id = %s AND s.status = 'free' AND s.starts_at >= %s"
                " ORDER BY s.starts_at",
                (case_id, tomorrow),
            ).fetchall()
            if offered:
                slots = "; ".join(f"slot {sid} {when(t)}" for sid, t in offered)
                lines.append(f"  Offered and still free: {slots}.")
    return "\n".join(lines)
