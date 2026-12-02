"""What happened to each repair case, for the management screens (D38): the cases board, a
case's timeline, and the tenant and handyman profiles. Read through the read-only web role."""

from __future__ import annotations

import datetime as dt

import psycopg

from app.config import get_settings
from data.seeds import load_reference
from db.records import MADRID

STATES = {
    "reported": "Case opened",
    "payer_decided": "Payer decided",
    "slots_offered": "Slots offered to the tenant",
    "pending_owner_approval": "Waiting for the owner's approval",
    "pending_owner_review": "Owner asked to review who pays",
    "confirmed": "Visit confirmed",
    "escalated": "Handed to a person",
    "cancelled": "Cancelled",
    "closed_rejected": "Rejected by the owner",
}
NOTIFICATIONS = {
    "approval_requested": "asked to approve the cost",
    "review_requested": "asked to review who pays",
    "booking_confirmed": "visit confirmed",
    "approval_approved": "the owner approved",
    "approval_rejected": "the owner rejected",
    "review_approved": "the owner will pay",
    "review_rejected": "the owner keeps the tenant as payer",
}
OPEN_STATES = ("reported", "payer_decided", "slots_offered", "pending_owner_approval",
               "pending_owner_review")  # fmt: skip


def now() -> dt.datetime:
    """The app's 'today' (D17, pinned in tests) at the current Madrid time."""
    clock = dt.datetime.now(MADRID)
    return dt.datetime.combine(get_settings().today, clock.time(), MADRID)


def category(name: str) -> str:
    return name.replace("_", " ").capitalize()


def _rows(web: psycopg.Connection, sql: str, params: dict | tuple = ()) -> list[dict]:
    cur = web.execute(sql, params)
    keys = [c.name for c in cur.description]
    return [dict(zip(keys, r, strict=True)) for r in cur.fetchall()]


CASES = (
    "SELECT k.id, k.category, k.state, k.payer, k.estimated_cost_eur AS estimate, k.cause,"
    " k.description, k.created_at, k.tenant_id, t.name AS tenant, k.contract_id, p.address,"
    " o.name AS owner, o.id AS owner_id, v.public_id,"
    " (SELECT max(at) FROM case_transitions x WHERE x.case_id = k.id) AS updated_at,"
    " b.status AS booking, s.starts_at AS visit, h.id AS handyman_id, h.name AS handyman,"
    " a.status AS approval, a.kind AS approval_kind, a.created_at AS asked_at,"
    " a.decided_at, a.amount_eur AS approval_eur,"
    " (SELECT count(*) FROM escalations e WHERE e.case_id = k.id AND e.status = 'open')"
    "   AS open_escalations"
    " FROM cases k JOIN tenants t ON t.id = k.tenant_id"
    " JOIN contracts c ON c.id = k.contract_id JOIN properties p ON p.id = c.property_id"
    " JOIN owners o ON o.id = c.owner_id JOIN conversations v ON v.id = k.conversation_id"
    " LEFT JOIN LATERAL (SELECT * FROM bookings WHERE case_id = k.id"
    "   ORDER BY status = 'cancelled', id DESC LIMIT 1) b ON true"
    " LEFT JOIN slots s ON s.id = b.slot_id LEFT JOIN handymen h ON h.id = b.handyman_id"
    " LEFT JOIN LATERAL (SELECT * FROM approvals WHERE case_id = k.id ORDER BY id DESC LIMIT 1)"
    "   a ON true"
)


def _owner_status(c: dict) -> dict:
    """Where the conversation with the owner stands: nothing asked, waiting, answered."""
    if c["approval"] is None:
        return {"key": "none", "text": "Not needed"}
    what = "cost" if c["approval_kind"] == "cost" else "who pays"
    if c["approval"] == "pending":
        return {"key": "waiting", "text": f"Waiting ({what})", "since": c["asked_at"]}
    return {"key": c["approval"], "text": f"{c['approval'].capitalize()} ({what})",
            "since": c["decided_at"]}  # fmt: skip


def _decorate(c: dict, at: dt.datetime) -> dict:
    c["owner_status"] = _owner_status(c)
    c["open"] = c["state"] in OPEN_STATES or c["open_escalations"] > 0
    c["visit_past"] = c["visit"] is not None and c["visit"] < at
    c["label"] = category(c["category"])
    return c


def board(web: psycopg.Connection) -> list[dict]:
    """Every case, open ones first, newest first."""
    at = now()
    cases = [_decorate(c, at) for c in _rows(web, CASES + " ORDER BY k.id DESC")]
    return sorted(cases, key=lambda c: not c["open"])


def case(web: psycopg.Connection, case_id: int) -> dict | None:
    rows = _rows(web, CASES + " WHERE k.id = %(id)s", {"id": case_id})
    if not rows:
        return None
    c = _decorate(rows[0], now())
    c["pending_approval_id"] = web.execute(
        "SELECT id FROM approvals WHERE case_id = %s AND status = 'pending'", (case_id,)
    ).fetchone()
    c["escalations"] = _rows(
        web,
        "SELECT id, reason, status, created_at FROM escalations WHERE case_id = %s ORDER BY id",
        (case_id,),
    )
    c["timeline"] = timeline(web, case_id)
    return c


def timeline(web: psycopg.Connection, case_id: int) -> list[dict]:
    """Everything that happened to a case, oldest first: state changes, messages to the owner,
    the handyman and the tenant, the owner's answers, hand-offs to a person."""
    events: list[dict] = []
    for t in _rows(web, "SELECT from_state, to_state, actor, at FROM case_transitions"
                   " WHERE case_id = %s ORDER BY id", (case_id,)):  # fmt: skip
        text = STATES.get(t["to_state"], t["to_state"])
        if t["from_state"] == "pending_owner_approval" and t["to_state"] == "payer_decided":
            text = "Approved: visit slots can be offered"  # D39
        if t["from_state"] == "escalated" and t["to_state"] in ("payer_decided", "cancelled"):
            text = ("Back to booking after the team's approval" if t["to_state"] == "payer_decided"
                    else "Cancelled by the team")  # D43  # fmt: skip
        events.append({"at": t["at"], "who": t["actor"], "kind": "state", "text": text})
    for n in _rows(web, "SELECT recipient_type, kind, created_at FROM notifications"
                   " WHERE case_id = %s ORDER BY id", (case_id,)):  # fmt: skip
        what = NOTIFICATIONS.get(n["kind"], n["kind"].replace("_", " "))
        events.append({"at": n["created_at"], "who": "system", "kind": "message",
                       "text": f"Message to the {n['recipient_type']}: {what}"})  # fmt: skip
    for a in _rows(web, "SELECT kind, amount_eur, status, decided_at FROM approvals"
                   " WHERE case_id = %s AND decided_at IS NOT NULL", (case_id,)):  # fmt: skip
        what = f"the cost ({a['amount_eur']} €)" if a["kind"] == "cost" else "who pays"
        events.append({"at": a["decided_at"], "who": "owner", "kind": "answer",
                       "text": f"Owner answered on {what}: {a['status']}"})  # fmt: skip
    for d in _rows(web, "SELECT decision, decided_by, decided_at, owner_asked_at, payer,"
                   " estimate_eur FROM escalations WHERE case_id = %s", (case_id,)):  # fmt: skip
        if d["owner_asked_at"]:
            events.append({"at": d["owner_asked_at"], "who": "operator", "kind": "answer",
                           "text": "The team passed it to the owner"})  # fmt: skip
        if d["decision"] and d["decided_by"] == "team":
            terms = f": {d['payer']} pays {d['estimate_eur']} €" if d["payer"] else ""
            events.append({"at": d["decided_at"], "who": "operator", "kind": "answer",
                           "text": f"The team {d['decision']} it{terms}"})  # fmt: skip
    for e in _rows(web, "SELECT reason, created_at FROM escalations WHERE case_id = %s",
                   (case_id,)):  # fmt: skip
        by_code = e["reason"].startswith(
            f"[repair_needs_person] case {case_id}: the owner rejected"
        )
        who = "system" if by_code else "agent"  # D41: a rejection is handed over by code
        events.append({"at": e["created_at"], "who": who, "kind": "escalation",
                       "text": f"Handed to a person: {e['reason']}"})  # fmt: skip
    # Same instant (one transaction): the cause first, then the state, then the messages.
    rank = {"answer": 0, "state": 1, "escalation": 1, "message": 2}
    return sorted(events, key=lambda e: (e["at"], rank[e["kind"]]))


def tenant(web: psycopg.Connection, tenant_id: str) -> dict | None:
    rows = _rows(web, "SELECT id, name, email, phone FROM tenants WHERE id = %s", (tenant_id,))
    if not rows:
        return None
    t = rows[0]
    t["contracts"] = _rows(
        web,
        "SELECT c.id, c.source, p.address, o.name AS owner FROM contract_tenants ct"
        " JOIN contracts c ON c.id = ct.contract_id JOIN properties p ON p.id = c.property_id"
        " JOIN owners o ON o.id = c.owner_id WHERE ct.tenant_id = %s ORDER BY c.id",
        (tenant_id,),
    )
    t["conversations"] = _rows(
        web,
        "SELECT v.public_id, v.contract_id, v.created_at,"
        " (SELECT count(*) FROM messages m WHERE m.conversation_id = v.id) AS messages,"
        " (SELECT max(created_at) FROM messages m WHERE m.conversation_id = v.id) AS last_at"
        " FROM conversations v WHERE v.tenant_id = %s ORDER BY v.id DESC",
        (tenant_id,),
    )
    at = now()
    own = _rows(web, CASES + " WHERE k.tenant_id = %(t)s ORDER BY k.id DESC", {"t": tenant_id})
    t["cases"] = [_decorate(c, at) for c in own]
    return t


def handyman(web: psycopg.Connection, handyman_id: str) -> dict | None:
    rows = _rows(web, "SELECT id, name, skills, zones FROM handymen WHERE id = %s",
                 (handyman_id,))  # fmt: skip
    if not rows:
        return None
    h, at = rows[0], now()
    visits = _rows(
        web,
        "SELECT b.status, s.starts_at, s.ends_at, k.id AS case_id, k.category, k.state,"
        " t.id AS tenant_id, t.name AS tenant, p.address FROM bookings b"
        " JOIN slots s ON s.id = b.slot_id JOIN cases k ON k.id = b.case_id"
        " JOIN tenants t ON t.id = k.tenant_id JOIN contracts c ON c.id = k.contract_id"
        " JOIN properties p ON p.id = c.property_id WHERE b.handyman_id = %s"
        " ORDER BY s.starts_at",
        (handyman_id,),
    )
    for v in visits:
        v["label"] = category(v["category"])
    h["upcoming"] = [v for v in visits if v["starts_at"] >= at and v["status"] != "cancelled"]
    h["past"] = [v for v in visits if v["starts_at"] < at and v["status"] != "cancelled"][::-1]
    h["cancelled"] = [v for v in visits if v["status"] == "cancelled"]
    h["free"] = _rows(
        web,
        "SELECT starts_at, ends_at FROM slots WHERE handyman_id = %s AND status = 'free'"
        " AND starts_at >= %s ORDER BY starts_at LIMIT 8",
        (handyman_id, at),
    )
    return h


ESCALATIONS = (
    "SELECT e.id, e.reason, e.status, e.created_at, e.case_id, v.id AS conversation_id,"
    " v.public_id, v.contract_id, t.id AS tenant_id, t.name AS tenant, p.address,"
    " e.decision, e.decided_by, e.decided_at, e.owner_asked_at, e.payer, e.estimate_eur,"
    " k.state AS case_state, k.category, k.payer AS case_payer,"
    " k.estimated_cost_eur AS case_estimate, p.approval_threshold_eur AS threshold,"
    " o.name AS owner"
    " FROM escalations e JOIN conversations v ON v.id = e.conversation_id"
    " JOIN tenants t ON t.id = v.tenant_id JOIN contracts c ON c.id = v.contract_id"
    " JOIN properties p ON p.id = c.property_id JOIN owners o ON o.id = c.owner_id"
    " LEFT JOIN cases k ON k.id = e.case_id"
)
DECIDED = {
    ("approved", "team"): "Approved by the team",
    ("rejected", "team"): "Rejected by the team",
    ("approved", "owner"): "Approved by the owner",
    ("rejected", "owner"): "Rejected by the owner",
}


def _handoff(e: dict) -> dict:
    """What the team can do with a hand-off now (D43)."""
    e["permission"] = e["reason"].startswith("[owner_permission/")  # answered as a request
    e["repair"] = e["case_state"] == "escalated"
    e["label"] = category(e["category"]) if e["category"] else None
    e["outcome"] = DECIDED.get((e["decision"], e["decided_by"]))
    undecided = not e["permission"] and not e["owner_asked_at"] and not e["decision"]
    e["can_decide"] = undecided and (e["repair"] or (e["status"] == "open" and not e["case_id"]))
    e["reply_only"] = (
        e["status"] == "open" and e["case_id"] and not e["repair"] and not (e["owner_asked_at"])
    )
    e["owner_turn"] = (e["status"] == "open" and e["owner_asked_at"] is not None
                       and not e["decision"])  # fmt: skip
    return e


def conversation_handoffs(web: psycopg.Connection, conversation_id: int) -> list[dict]:
    """What one conversation handed to a person, open first (D43)."""
    rows = _rows(web, ESCALATIONS + " WHERE e.conversation_id = %(c)s"
                 " ORDER BY e.status = 'resolved', e.id DESC", {"c": conversation_id})  # fmt: skip
    return [_handoff(e) for e in rows if not e["reason"].startswith("[owner_permission/")]


def escalations(web: psycopg.Connection) -> list[dict]:
    """Everything handed to a person, open first, newest first (D38)."""
    rows = _rows(web, ESCALATIONS + " ORDER BY e.status = 'resolved', e.id DESC")
    return [_handoff(e) for e in rows]


def escalation(web: psycopg.Connection, escalation_id: int) -> dict | None:
    rows = _rows(web, ESCALATIONS + " WHERE e.id = %(id)s", {"id": escalation_id})
    if not rows:
        return None
    e = _handoff(rows[0])
    e["messages"] = _rows(
        web,
        "SELECT id, role, content, created_at FROM (SELECT * FROM messages"
        " WHERE conversation_id = %s ORDER BY id DESC LIMIT 12) m ORDER BY id",
        (e["conversation_id"],),
    )
    return e


def conversation_cases(web: psycopg.Connection, conversation_id: int) -> list[dict]:
    """The cases opened in one conversation, newest first, each as on its case page (D40)."""
    ids = [r[0] for r in web.execute(
        "SELECT id FROM cases WHERE conversation_id = %s ORDER BY id DESC LIMIT 3",
        (conversation_id,),
    )]  # fmt: skip
    return [c for c in (case(web, i) for i in ids) if c is not None]


CALENDAR_SLOTS = 12


def calendar(web: psycopg.Connection, conversation_id: int) -> dict | None:
    """The calendar of the handymen who could do the conversation's newest case (right skill,
    right zone): their next slots, and which were offered to this case, booked for it or taken
    by someone else (D40). None before there is a case."""
    found = web.execute(
        "SELECT k.id, k.category, p.zone FROM cases k"
        " JOIN contracts c ON c.id = k.contract_id JOIN properties p ON p.id = c.property_id"
        " WHERE k.conversation_id = %s ORDER BY k.id DESC LIMIT 1",
        (conversation_id,),
    ).fetchone()
    if found is None:
        return None
    case_id, category_name, zone = found
    entry = load_reference().repair_catalog.get(category_name)  # seeded, as the tools read it
    if entry is None:  # a category the seeds do not know: no calendar rather than an error
        return None
    skill = entry.required_skill
    earliest = dt.datetime.combine(get_settings().today + dt.timedelta(days=1), dt.time(), MADRID)
    select = (
        "SELECT s.id, s.starts_at, s.ends_at, s.status, h.id AS handyman_id, h.name AS handyman,"
        " EXISTS (SELECT 1 FROM slot_offers o WHERE o.slot_id = s.id AND o.case_id = %(case)s)"
        "   AS offered,"
        " (SELECT b.case_id FROM bookings b WHERE b.slot_id = s.id AND b.status <> 'cancelled'"
        "   LIMIT 1) AS booked_for"
        " FROM slots s JOIN handymen h ON h.id = s.handyman_id"
    )
    params = {"case": case_id, "skill": skill, "zone": zone, "from": earliest,
              "n": CALENDAR_SLOTS}  # fmt: skip
    ahead = _rows(
        web,
        select + " WHERE %(skill)s = ANY (h.skills) AND %(zone)s = ANY (h.zones)"
        " AND s.starts_at >= %(from)s ORDER BY s.starts_at, s.id LIMIT %(n)s",
        params,
    )
    own = _rows(web, select + " WHERE s.id IN (SELECT slot_id FROM slot_offers WHERE case_id ="
                " %(case)s UNION SELECT slot_id FROM bookings WHERE case_id = %(case)s"
                " AND status <> 'cancelled')", params)  # fmt: skip
    slots = {s["id"]: s for s in ahead + own}
    for s in slots.values():
        if s["booked_for"] == case_id:
            s["mark"], s["text"] = "booked", "booked for this case"
        elif s["status"] != "free":
            s["mark"], s["text"] = "taken", "taken"
        elif s["offered"]:
            s["mark"], s["text"] = "offered", "offered to the tenant"
        else:
            s["mark"], s["text"] = "free", "free"
    ordered = sorted(slots.values(), key=lambda s: (s["starts_at"], s["id"]))
    days: dict[dt.date, list[dict]] = {}
    for s in ordered:
        days.setdefault(s["starts_at"].astimezone(MADRID).date(), []).append(s)
    handymen = sorted({(s["handyman_id"], s["handyman"]) for s in ordered})
    return {"case_id": case_id, "label": category(category_name), "skill": skill, "zone": zone,
            "days": days, "handymen": handymen,
            "counts": {m: sum(s["mark"] == m for s in ordered)
                       for m in ("offered", "booked")}}  # fmt: skip


FIELD_LABELS = {"pets": "Pet", "subletting_and_occupants": "Subletting / occupants",
                "works_and_alterations": "Works"}  # fmt: skip
REQUESTS = (
    "SELECT r.id, r.field, r.request, r.status, r.created_at, r.decided_at, r.escalation_id,"
    " r.tenant_id, t.name AS tenant, o.name AS owner, p.address, v.public_id"
    " FROM owner_requests r JOIN tenants t ON t.id = r.tenant_id"
    " JOIN owners o ON o.id = r.owner_id JOIN contracts c ON c.id = r.contract_id"
    " JOIN properties p ON p.id = c.property_id JOIN conversations v ON v.id = r.conversation_id"
)


def owner_requests(web: psycopg.Connection, conversation_id: int | None = None) -> list[dict]:
    """Requests to the owner (D42), pending first, newest first; one conversation's or all."""
    where = " WHERE r.conversation_id = %(c)s" if conversation_id is not None else ""
    rows = _rows(web, REQUESTS + where + " ORDER BY r.status <> 'pending', r.id DESC",
                 {"c": conversation_id})  # fmt: skip
    for r in rows:
        r["label"] = FIELD_LABELS.get(r["field"], r["field"])
    return rows
