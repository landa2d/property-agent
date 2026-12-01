"""What the screens read: the tenant's own rows as agent_app under RLS, everything else
through the read-only web role (D26)."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from agent.context import when
from db.people import PLACEHOLDER_ADDRESS, PLACEHOLDER_NAME


def tenants(web: psycopg.Connection) -> list[dict]:
    rows = web.execute(
        "SELECT t.id, t.name, ct.contract_id, p.address, c.source FROM tenants t"
        " JOIN contract_tenants ct ON ct.tenant_id = t.id"
        " JOIN contracts c ON c.id = ct.contract_id JOIN properties p ON p.id = c.property_id"
        " ORDER BY c.source = 'uploaded' DESC, t.id, ct.contract_id"  # newest work first (D37)
    ).fetchall()
    keys = ("id", "name", "contract_id", "address", "source")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def conversation(web: psycopg.Connection, conversation_id: int) -> dict:
    row = web.execute(
        "SELECT v.tenant_id, t.name, v.contract_id, p.address, v.created_at FROM conversations v"
        " JOIN tenants t ON t.id = v.tenant_id JOIN contracts c ON c.id = v.contract_id"
        " JOIN properties p ON p.id = c.property_id WHERE v.id = %s",
        (conversation_id,),
    ).fetchone()
    keys = ("tenant_id", "tenant", "contract_id", "address", "created_at")
    return dict(zip(keys, row, strict=True))


def messages(web: psycopg.Connection, conversation_id: int, after: int = 0) -> list[dict]:
    rows = web.execute(
        "SELECT id, role, content FROM messages WHERE conversation_id = %s AND id > %s ORDER BY id",
        (conversation_id, after),
    ).fetchall()
    return [{"id": r[0], "role": r[1], "content": r[2]} for r in rows]


def last_message_id(web: psycopg.Connection, conversation_id: int) -> int:
    return web.execute(
        "SELECT coalesce(max(id), 0) FROM messages WHERE conversation_id = %s", (conversation_id,)
    ).fetchone()[0]


def turn_running(web: psycopg.Connection, conversation_id: int) -> bool:
    """Whether a turn holds the conversation's lock (D20), without taking it.

    A one-bigint advisory lock shows in pg_locks as classid 0, objid the key, objsubid 1; the
    two-key locks of the open-cases trigger use objsubid 2, so they never match.
    """
    return web.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_locks l JOIN pg_database d ON d.oid = l.database"
        " WHERE l.locktype = 'advisory' AND d.datname = current_database()"
        " AND l.classid = 0 AND l.objid = %s AND l.objsubid = 1 AND l.granted)",
        (conversation_id,),
    ).fetchone()[0]


def steps(web: psycopg.Connection, conversation_id: int, after: int) -> list[tuple[str, dict]]:
    """The logged steps of the turn that started after message `after` (kinds and payloads)."""
    return web.execute(
        "SELECT e.kind, e.payload FROM agent_events e WHERE e.conversation_id = %s"
        " AND e.turn = (SELECT count(*) FROM messages WHERE conversation_id = %s"
        " AND role = 'user')"
        " AND EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = %s AND m.id > %s"
        " AND m.role = 'user')"
        " ORDER BY e.seq",
        (conversation_id, conversation_id, conversation_id, after),
    ).fetchall()


def cases(web: psycopg.Connection, tenant_id: str, contract_id: str) -> list[dict]:
    """The tenant's repair cases on this contract, newest first, as the chat badge shows them."""
    rows = web.execute(
        "SELECT k.id, k.category, k.state, k.payer, k.estimated_cost_eur,"
        " (SELECT s.starts_at FROM bookings b JOIN slots s ON s.id = b.slot_id"
        "  WHERE b.case_id = k.id AND b.status <> 'cancelled'),"
        " (SELECT b.status FROM bookings b WHERE b.case_id = k.id AND b.status <> 'cancelled'),"
        " (SELECT a.status FROM approvals a WHERE a.case_id = k.id ORDER BY a.id DESC LIMIT 1),"
        " (SELECT a.kind FROM approvals a WHERE a.case_id = k.id ORDER BY a.id DESC LIMIT 1)"
        " FROM cases k WHERE k.tenant_id = %s AND k.contract_id = %s ORDER BY k.id DESC",
        (tenant_id, contract_id),
    ).fetchall()
    return [
        {"id": r[0], "category": r[1], "state": r[2], "payer": r[3], "estimate": r[4],
         "visit": r[5] and when(r[5]), "booking": r[6], "approval": r[7], "review": r[8] == "payer"}
        for r in rows
    ]  # fmt: skip


# ---------------------------------------------------------------- trace


@dataclass
class Item:
    """One line of the trace, from whichever table recorded it."""

    at: dt.datetime
    rank: int  # tie-break inside one transaction: the step, then its consequences
    id: int
    kind: str
    data: dict = field(default_factory=dict)

    @property
    def key(self) -> tuple:
        return (self.at, self.rank, self.id)


@dataclass
class Turn:
    number: int
    items: list[Item] = field(default_factory=list)


def trace(web: psycopg.Connection, conversation_id: int) -> tuple[list[Turn], dict]:
    """Every step of a conversation in time order, grouped by turn, and the totals.

    The agent's steps come from agent_events; what the DB and the owner did come from
    case_transitions, approvals and notifications (D25 L7). Items before the first tenant
    message, or after a turn's reply, belong to the turn they follow.
    """
    items: list[Item] = []
    for mid, role, content, at in web.execute(
        "SELECT id, role, content, created_at FROM messages WHERE conversation_id = %s",
        (conversation_id,),
    ):
        starts = role in ("user", "event")  # a system notice starts a turn too (D38)
        items.append(Item(at, 0 if starts else 4, mid, role, {"text": content}))
    for row in web.execute(
        "SELECT id, kind, payload, input_tokens, output_tokens, cache_read_tokens, cost_usd,"
        " latency_ms, created_at FROM agent_events WHERE conversation_id = %s",
        (conversation_id,),
    ):
        eid, kind, payload, tin, tout, tcache, cost, latency, at = row
        payload = {k: v for k, v in payload.items() if k != "detail"}  # raw DB errors stay out
        items.append(
            Item(at, 1, eid, kind, {
                "payload": payload, "input_tokens": tin, "output_tokens": tout,
                "cache_read_tokens": tcache, "cost_usd": float(cost) if cost is not None else None,
                "latency_ms": latency,
            })
        )  # fmt: skip
    case_ids = [
        r[0]
        for r in web.execute("SELECT id FROM cases WHERE conversation_id = %s", (conversation_id,))
    ]
    for tid, case_id, src, dst, actor, at in web.execute(
        "SELECT id, case_id, from_state, to_state, actor, at FROM case_transitions"
        " WHERE case_id = ANY(%s)",
        (case_ids,),
    ):
        items.append(Item(at, 2, tid, "transition", {
            "case_id": case_id, "from": src, "to": dst, "actor": actor}))  # fmt: skip
    for aid, case_id, amount, status, created, decided, kind in web.execute(
        "SELECT id, case_id, amount_eur, status, created_at, decided_at, kind FROM approvals"
        " WHERE case_id = ANY(%s)",
        (case_ids,),
    ):
        review = kind == "payer"
        items.append(Item(created, 2, aid, "approval_requested", {
            "case_id": case_id, "amount_eur": amount, "review": review}))  # fmt: skip
        if decided:
            items.append(Item(decided, 2, aid, "approval_decided", {
                "case_id": case_id, "decision": status, "review": review}))  # fmt: skip
    for nid, case_id, rtype, kind, at in web.execute(
        "SELECT id, case_id, recipient_type, kind, created_at FROM notifications"
        " WHERE case_id = ANY(%s)",
        (case_ids,),
    ):
        items.append(Item(at, 3, nid, "notification", {
            "case_id": case_id, "recipient": rtype, "kind": kind}))  # fmt: skip
    items.sort(key=lambda i: i.key)

    cited = {
        c for i in items if i.kind == "reply" for c in i.data["payload"].get("cited_clause_ids", [])
    }
    clauses = {
        r[0]: {"number": r[1], "title": r[2], "text": r[3]}
        for r in web.execute(
            "SELECT id, number, title, text FROM clauses WHERE id = ANY(%s)", (sorted(cited),)
        )
    }
    turns: list[Turn] = [Turn(0)]
    for item in items:
        if item.kind in ("user", "event"):
            turns.append(Turn(len(turns)))
        if item.kind == "reply":
            item.data["clauses"] = [
                {"id": c, **clauses[c]} for c in item.data["payload"].get("cited_clause_ids", [])
                if c in clauses
            ]  # fmt: skip
        turns[-1].items.append(item)
    if not turns[0].items:
        turns.pop(0)

    calls = [i.data for i in items if i.kind == "model_call"]
    totals = {
        "turns": sum(1 for i in items if i.kind in ("user", "event")),
        "model_calls": len(calls),
        "tool_calls": sum(1 for i in items if i.kind == "tool_call"),
        "tool_errors": sum(1 for i in items if i.kind == "tool_error"),
        "input_tokens": sum(c["input_tokens"] or 0 for c in calls),
        "output_tokens": sum(c["output_tokens"] or 0 for c in calls),
        "cache_read_tokens": sum(c["cache_read_tokens"] or 0 for c in calls),
        "cost_usd": sum(c["cost_usd"] or 0 for c in calls),
    }
    return turns, totals


# ---------------------------------------------------------------- eval results (D31)

RESULTS_DIR = Path(__file__).resolve().parents[2] / "evals" / "results"


def latest_eval_run(results_dir: Path = RESULTS_DIR) -> tuple[dict | None, dict[str, dict]]:
    """The newest saved agent run whose scenarios recorded their path, and its scenarios by id.

    Files are named <date>_<agent>-<model>_<sha>.json; the newest by date, then by file time.
    """
    files = [
        f
        for f in results_dir.glob("*_*-*_*.json")
        if not f.name.startswith(("judge_", "extraction_"))
    ]
    for f in sorted(files, key=lambda f: (f.name[:10], f.stat().st_mtime), reverse=True):
        data = json.loads(f.read_text(encoding="utf-8"))
        scenarios = data.get("scenarios", [])
        if scenarios and all("path" in s for s in scenarios):
            return {**data["run"], "file": f.name}, {s["id"]: s for s in scenarios}
    return None, {}


# ---------------------------------------------------------------- database screen (D37)


def _rows(web: psycopg.Connection, sql: str, *params) -> list[dict]:
    cur = web.execute(sql, params)
    keys = [c.name for c in cur.description]
    return [dict(zip(keys, r, strict=True)) for r in cur.fetchall()]


def database(web: psycopg.Connection, today: dt.date) -> dict[str, list[dict]]:
    """Every owner, property, tenant, handyman and contract, for the management team."""
    contracts = _rows(
        web,
        "SELECT c.id, c.source, p.address, o.name AS owner,"
        " string_agg(t.name, ', ' ORDER BY t.id) AS tenants"
        " FROM contracts c JOIN properties p ON p.id = c.property_id"
        " JOIN owners o ON o.id = c.owner_id"
        " JOIN contract_tenants ct ON ct.contract_id = c.id JOIN tenants t ON t.id = ct.tenant_id"
        " GROUP BY c.id, c.source, p.address, o.name ORDER BY c.source = 'uploaded' DESC, c.id",
    )
    terms: dict[str, list[dict]] = {}
    for t in _rows(
        web,
        "SELECT tm.contract_id, tm.field, tm.value, tm.status, k.number, k.title"
        " FROM contract_terms tm LEFT JOIN clauses k ON k.id = tm.clause_id",
    ):
        terms.setdefault(t["contract_id"], []).append(t)
    for c in contracts:
        c["terms"] = terms.get(c["id"], [])
    return {
        "contracts": contracts,
        "tenants": _rows(
            web,
            "SELECT t.id, t.name, t.email, t.phone, ct.contract_id, p.address, c.source"
            " FROM tenants t JOIN contract_tenants ct ON ct.tenant_id = t.id"
            " JOIN contracts c ON c.id = ct.contract_id JOIN properties p ON p.id = c.property_id"
            " ORDER BY c.source = 'uploaded' DESC, t.id",
        ),
        "owners": _rows(
            web,
            "SELECT o.id, o.name, o.proxy_name, o.email, o.phone,"
            " count(p.id) AS properties, coalesce(max(p.approval_threshold_eur), 0) AS threshold,"
            " bool_or(o.id LIKE 'o\\_u%%') AS uploaded"
            " FROM owners o LEFT JOIN properties p ON p.owner_id = o.id"
            " GROUP BY o.id ORDER BY bool_or(o.id LIKE 'o\\_u%%') DESC, o.id",
        ),
        "properties": _rows(
            web,
            "SELECT p.id, p.address, p.zone, o.name AS owner, p.approval_threshold_eur"
            " FROM properties p JOIN owners o ON o.id = p.owner_id"
            " ORDER BY p.id LIKE 'p\\_u%%' DESC, p.id",
        ),
        "handymen": _rows(
            web,
            "SELECT h.id, h.name, h.skills, h.zones,"
            " count(s.id) FILTER (WHERE s.status = 'free' AND s.starts_at >= %s) AS free_slots"
            " FROM handymen h LEFT JOIN slots s ON s.handyman_id = h.id"
            " GROUP BY h.id ORDER BY h.id",
            today,
        ),
    }


# ---------------------------------------------------------------- missing data (D37)

CONTACT_FIELDS = ("email", "phone")


def missing(
    web: psycopg.Connection, contract_id: str | None = None, notes: dict | None = None
) -> dict[str, dict]:
    """What each contract's records lack, by contract id; contracts that lack nothing are left
    out. A lease holds no contact details, so an uploaded one has none until someone adds
    them. `alert` is what the warning icon is for (the people's details and the handyman
    zone); `terms` are the terms the lease does not settle, which the agent escalates (rule 6),
    listed for context only: a seed lease has them on purpose."""
    found: dict[str, dict] = {}

    def entry(cid: str) -> dict:
        return found.setdefault(
            cid, {"contacts": [], "zone": False, "address": None, "notes": [], "terms": []}
        )

    people = web.execute(
        "SELECT ct.contract_id, 'tenant', t.name, t.email, t.phone, t.id FROM contract_tenants ct"
        " JOIN tenants t ON t.id = ct.tenant_id WHERE %(c)s::text IS NULL OR ct.contract_id = %(c)s"
        " UNION ALL"
        " SELECT c.id, 'owner', o.name, o.email, o.phone, o.id FROM contracts c"
        " JOIN owners o ON o.id = c.owner_id WHERE %(c)s::text IS NULL OR c.id = %(c)s"
        " ORDER BY 1, 2 DESC, 3",
        {"c": contract_id},
    ).fetchall()
    for cid, role, name, email, phone, person_id in people:
        lacks = [f for f, v in zip(CONTACT_FIELDS, (email, phone), strict=True) if not v.strip()]
        if PLACEHOLDER_NAME.fullmatch(name):  # the lease's name could not be used (D37)
            lacks.insert(0, "name")
        if lacks:
            entry(cid)["contacts"].append(
                {"id": person_id, "role": role, "name": name, "fields": lacks}
            )
    for cid, property_id, address, zone in web.execute(
        "SELECT c.id, p.id, p.address, p.zone FROM contracts c"
        " JOIN properties p ON p.id = c.property_id"
        " WHERE (p.zone = 'unassigned' OR p.address LIKE 'Address not read%%')"
        " AND (%(c)s::text IS NULL OR c.id = %(c)s)",
        {"c": contract_id},
    ):
        if zone == "unassigned":
            entry(cid)["zone"] = True
            entry(cid)["property_id"] = property_id
        if PLACEHOLDER_ADDRESS.fullmatch(address):
            entry(cid)["address"] = property_id
    for cid, found_notes in (notes or {}).items():
        if found_notes and contract_id in (None, cid):
            entry(cid)["notes"] = found_notes
    for cid, term, status, number, title in web.execute(
        "SELECT tm.contract_id, tm.field, tm.status, k.number, k.title FROM contract_terms tm"
        " LEFT JOIN clauses k ON k.id = tm.clause_id"
        " WHERE tm.status <> 'stated' AND (%(c)s::text IS NULL OR tm.contract_id = %(c)s)"
        " ORDER BY tm.contract_id, tm.field",
        {"c": contract_id},
    ):
        if cid in found or contract_id:  # context for an alert, not an alert of its own
            entry(cid)["terms"].append(
                {
                    "field": term,
                    "status": status,
                    "clause": f"{number} · {title}" if number else "",
                }
            )
    for item in found.values():
        item["alert"] = bool(item["contacts"] or item["zone"] or item["address"] or item["notes"])
        item["count"] = (
            len(item["contacts"]) + item["zone"] + bool(item["address"]) + len(item["notes"])
        )
        item["tip"] = _tip(item)
    return found


def _either(words: list[str]) -> str:
    """'email', 'email or phone', 'name, email or phone'."""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} or {words[-1]}"


def _tip(item: dict) -> str:
    """The icon's hover text: what is missing, in one line per person."""
    lines = [f"No {_either(p['fields'])} for {p['name']} ({p['role']})" for p in item["contacts"]]
    if item["address"]:
        lines.append("The address could not be read")
    if item["zone"]:
        lines.append("No handyman covers the address")
    if item["notes"]:
        n = len(item["notes"])
        lines.append(f"{n} thing{'s' if n > 1 else ''} to check from the upload")
    lines.append("Click for details")
    return "\n".join(lines)
