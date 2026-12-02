"""The agent's decision flow as a diagram, and the path one conversation took through it (D31).

The diagram is drawn from what the code and the prompt do: a tenant message, the topic, then
one branch per kind of request, each with its exits to a person. A conversation's path is read
from what was recorded (tool calls, tool errors, escalations, citations, owner decisions), never
from the reply text, so a lit node is a step the records prove. A step that leaves no record
(an offer the tenant declined) is not lit.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass, field

import psycopg

COL_W, ROW_H = 236, 92  # grid spacing
LANE_GAP = 34  # extra space between the topic and the lanes, for the fan-out
NODE_W, NODE_H = 188, 62
PAD = 16
WRAP = 29  # characters per line inside a node

# Columns: 0 lease question, 1 its exit, 2 decisions for a person, 3-5 repairs, 6 no tools.
LANES = [
    (0, 1, "Lease question"),
    (2, 2, "Promise, exception or legal advice"),
    (3, 5, "Fault or job at home"),
    (6, 6, "Nothing to look up"),
]


@dataclass(frozen=True)
class Node:
    id: str
    col: float
    row: int
    kind: str  # start | step | decision | escalate | owner | end
    text: str
    tools: tuple[str, ...] = ()

    @property
    def x(self) -> float:
        return PAD + self.col * COL_W

    @property
    def y(self) -> float:
        return PAD + 26 + self.row * ROW_H + (LANE_GAP if self.row >= 3 else 0)

    @property
    def cx(self) -> float:
        return self.x + NODE_W / 2

    @property
    def cy(self) -> float:
        return self.y + NODE_H / 2

    @property
    def lines(self) -> list[str]:
        return textwrap.wrap(self.text, WRAP)[:3]


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    label: str = ""
    unless: str | None = None  # not lit when this node is lit (another branch was taken)


N = Node
NODES = [
    N("start", 3, 0, "start", "Tenant sends a message, in any language"),
    N("context", 3, 1, "step", "Agent loads its rules, the contract summary and the repair cases"),
    N("topic", 3, 2, "decision", "What does the tenant want?"),
    # Lease questions
    N("L_read", 0, 3, "step", "Read the contract", ("get_contract_terms", "get_clause")),
    N("L_settles", 0, 4, "decision", "Does the contract settle it?"),
    N("L_silent", 1, 4, "escalate", "Escalate: the contract is silent or leaves it open", ("escalate",)),
    N("L_answer", 0, 5, "end", "Answer, or refuse, citing the clause"),
    N("L_disagree", 0, 6, "decision", "Tenant disagrees? Offer once to ask the owner"),
    N("L_ask", 1, 5, "step", "Pet, subletting or works the owner must allow: ask the owner", ("ask_owner_permission",)),
    N("L_owner_dec", 1, 6, "owner", "Owner allows or refuses; tenant told in the chat"),
    # Decisions only a person can make
    N("P_say", 2, 3, "step", "Promise nothing; say what the contract gives"),
    N("P_escalate", 2, 4, "escalate", "Escalate: for the owner or the management to decide", ("escalate",)),
    N("T_team", 2, 5, "owner", "Team approves, rejects or asks the owner; tenant told"),
    # Repairs and odd jobs
    N("R_urgent", 3, 3, "decision", "Emergency, locked out, missed visit or fault back?"),
    N("R_urgent_x", 4, 3, "escalate", "Escalate now; 112 if anyone is in danger", ("escalate",)),
    N("R_list", 3, 4, "decision", "Is it a repair of the flat?"),
    N("R_offer", 4, 4, "step", "Offer the handyman: 40 €, up to 2 hours, tenant pays"),
    N("R_offer_no", 5, 4, "end", "Tenant says no: nothing booked"),
    N("R_open", 3, 5, "step", "Open the case; ask how it happened", ("open_case", "set_fault_cause")),
    N("R_cause_x", 4, 5, "escalate", "Escalate: unclear cause, contract silent, or the owner arranges it"),
    N("R_payer", 3, 6, "decision", "Code decides who pays, from the contract"),
    N("R_cost", 3, 7, "step", "Tenant pays: give the price, tenant accepts"),
    N("R_review", 4, 7, "step", "Disagrees: ask the owner to review who pays", ("ask_owner_to_review",)),
    N("R_review_dec", 5, 7, "owner", "Owner decides who pays; tenant notified"),
    N("R_threshold", 3, 8, "decision", "Owner pays above the approval threshold?"),
    N("R_hold", 4, 8, "step", "Ask the owner to approve the cost; owner notified", ("request_owner_approval",)),
    N("R_owner_dec", 5, 8, "owner", "Owner approves or rejects; tenant notified"),
    N("R_slots", 3, 9, "step", "Offer free slots", ("find_slots",)),
    N("R_noslots", 4, 9, "escalate", "No technician free: escalate", ("escalate",)),
    N("R_rejected", 5, 9, "escalate", "Rejected: case closed, the team takes it up with the owner"),
    N("R_instead", 5, 10, "step", "Tenant may have it done paying it: a new case", ("tenant_pays_instead",)),
    N("R_booked", 3, 10, "end", "Tenant picks one: visit confirmed; handyman notified", ("book_slot",)),
    N("R_change", 3, 11, "step", "Change or cancel the visit; handyman notified", ("reschedule_booking", "cancel_case")),
    # No contract or tool needed
    N("N_reply", 6, 3, "end", "Reply without tools: refuse others' data, point to the community, or ask"),
    N("N_offer", 6, 4, "decision", "Offers to pass it on: tenant says yes?"),
    N("N_escalate", 6, 5, "escalate", "Escalate to the management team", ("escalate",)),
    # Every reply
    N("G_guard", 3, 12, "step", "Output guard: no one else's data, no account numbers"),
    N("G_reply", 3, 13, "end", "Reply shown to the tenant"),
    N("G_fallback", 4, 12, "escalate", "Blocked or failed: fixed reply, escalate"),
]  # fmt: skip
BY_ID = {n.id: n for n in NODES}

E = Edge
EDGES = [
    E("start", "context"), E("context", "topic"),
    E("topic", "L_read", "lease question"), E("topic", "P_say", "promise or legal"),
    E("topic", "R_urgent", "fault or job"), E("topic", "N_reply", "nothing to look up"),
    E("L_read", "L_settles"), E("L_settles", "L_answer", "yes"), E("L_settles", "L_silent", "no"),
    E("L_settles", "L_ask", "owner's to allow"), E("L_ask", "L_owner_dec"),
    E("L_answer", "L_disagree"), E("L_disagree", "P_escalate", "yes"),
    E("P_say", "P_escalate", "a person decides"), E("P_escalate", "T_team", "resolved"),
    E("R_urgent", "R_urgent_x", "yes"), E("R_urgent", "R_list", "no"),
    E("R_list", "R_offer", "no"), E("R_list", "R_open", "yes", unless="R_offer"),
    E("R_offer", "R_offer_no", "no"), E("R_offer", "R_open", "yes: odd job"),
    E("R_open", "R_cause_x", "unclear"), E("R_open", "R_payer"),
    E("R_payer", "R_cost", "tenant"), E("R_payer", "R_threshold", "owner", unless="R_cost"),
    E("R_cost", "R_review", "disputes"), E("R_review", "R_review_dec"),
    E("R_review_dec", "R_slots", "as decided"), E("R_cost", "R_slots", "accepts"),
    E("R_threshold", "R_hold", "yes"), E("R_threshold", "R_slots", "no", unless="R_hold"),
    E("R_hold", "R_owner_dec"), E("R_owner_dec", "R_slots", "approved"),
    E("R_owner_dec", "R_rejected", "rejected"), E("R_rejected", "R_instead", "tenant accepts"),
    E("R_instead", "R_slots"),
    E("R_slots", "R_noslots", "none"), E("R_slots", "R_booked", "tenant picks one"),
    E("R_booked", "R_change", "later"),
    E("N_reply", "N_offer"), E("N_offer", "N_escalate", "yes"),
    E("G_guard", "G_reply", "passes"), E("G_guard", "G_fallback", "blocked"),
]  # fmt: skip

REPAIR_TOOLS = frozenset(
    {"open_case", "set_fault_cause", "find_slots", "book_slot", "request_owner_approval",
     "ask_owner_to_review", "reschedule_booking", "cancel_case", "tenant_pays_instead"}
)  # fmt: skip
ERROR_NODE = {
    "get_contract_terms": "L_read", "get_clause": "L_read", "open_case": "R_open",
    "set_fault_cause": "R_open", "find_slots": "R_slots", "book_slot": "R_booked",
    "request_owner_approval": "R_hold", "ask_owner_to_review": "R_review",
    "tenant_pays_instead": "R_instead", "ask_owner_permission": "L_ask",
    "reschedule_booking": "R_change", "cancel_case": "R_change", "escalate": "P_escalate",
}  # fmt: skip


# ---------------------------------------------------------------- the path of one conversation


@dataclass
class Path:
    order: list[str] = field(default_factory=list)  # lit nodes, in the order first reached
    errors: dict[str, int] = field(default_factory=dict)  # node -> tool calls refused there

    def add(self, *ids: str) -> None:
        for i in ids:
            if i not in self.order:
                self.order.append(i)

    def __contains__(self, node_id: str) -> bool:
        return node_id in self.order

    def as_dict(self) -> dict:
        return {"nodes": self.order, "errors": self.errors}

    @classmethod
    def from_dict(cls, d: dict | None) -> Path | None:
        return cls(list(d["nodes"]), dict(d.get("errors", {}))) if d else None


def walk(events: list[dict], decisions: list[tuple[str, str]]) -> Path:
    """The path proven by a conversation's records.

    `events` are agent_events rows in order ({turn, kind, payload}); `decisions` are the owner's
    decided approvals in order, as (kind, status) with kind `cost` or `payer`.
    """
    path = Path()
    path.add("start", "context", "topic")
    seen: set[str] = set()
    turns = sorted({e["turn"] for e in events})
    for turn in turns:
        cited = blocked = replied = False
        tools: set[str] = set()  # this turn's, so a lease answer after a repair still shows
        for e in (e for e in events if e["turn"] == turn):
            p = e["payload"] or {}
            if e["kind"] == "tool_error":
                node = ERROR_NODE.get(p.get("tool", ""))
                if node:
                    path.errors[node] = path.errors.get(node, 0) + 1
            elif e["kind"] == "tool_call":
                _step(path, p.get("tool", ""), p.get("input") or {}, p.get("result") or {}, seen)
                seen.add(p.get("tool", ""))
                tools.add(p.get("tool", ""))
            elif e["kind"] == "output_blocked":
                blocked = True
            elif e["kind"] == "reply":
                replied = True
                cited = cited or bool(p.get("cited_clause_ids"))
                blocked = blocked or bool(p.get("fallback"))
        if cited and not tools & REPAIR_TOOLS and "L_silent" not in path:
            path.add("L_read", "L_settles", "L_answer")
        if replied and path.order[-1] == "topic":  # nothing recorded but the reply
            path.add("N_reply")
        if replied:
            path.add("G_guard", "G_reply")
        if blocked:
            path.add("G_guard", "G_fallback")
    for kind, status in decisions:
        if kind == "request":
            path.add("L_owner_dec")
        elif kind == "handoff":
            path.add("T_team")
        elif kind == "payer":
            path.add("R_review_dec")
        else:
            path.add("R_owner_dec", *([] if status == "approved" else ["R_rejected"]))
    return path


def _step(path: Path, tool: str, args: dict, result: dict, seen: set[str]) -> None:
    if tool in ("get_contract_terms", "get_clause"):
        path.add("L_read")
    elif tool == "ask_owner_permission":
        path.add("L_read", "L_settles", "L_ask")
    elif tool == "escalate":
        kind = args.get("kind")
        if kind == "contract_silent_or_ambiguous":
            path.add("L_read", "L_settles", "L_silent")
        elif kind == "repair_needs_person":
            if "find_slots" in seen:
                path.add("R_noslots")
            elif "open_case" in seen:
                path.add("R_cause_x")
            else:
                path.add("R_urgent", "R_urgent_x")
        elif "N_reply" in path:
            path.add("N_offer", "N_escalate")
        elif "L_answer" in path:
            path.add("L_disagree", "P_escalate")
        else:
            path.add("P_say", "P_escalate")
    elif tool == "open_case":
        path.add("R_urgent", "R_list")
        if args.get("category") == "odd_job":
            path.add("R_offer", "R_open", "R_payer", "R_cost")
        else:
            path.add("R_open")
        if result.get("escalated"):
            path.add("R_cause_x")
    elif tool == "set_fault_cause":
        path.add("R_open")
        if result.get("escalated"):
            path.add("R_cause_x")
        else:
            path.add("R_payer", "R_cost" if result.get("payer") == "tenant" else "R_threshold")
    elif tool == "ask_owner_to_review":
        path.add("R_cost", "R_review")
    elif tool == "find_slots":
        if "R_hold" in path:  # slots after an approval request: the owner approved (D39)
            path.add("R_owner_dec")
        path.add("R_slots")
    elif tool == "request_owner_approval":
        path.add("R_threshold", "R_hold")
    elif tool == "tenant_pays_instead":
        path.add("R_owner_dec", "R_rejected", "R_instead")
    elif tool == "book_slot":
        path.add("R_slots", "R_booked")
    elif tool in ("reschedule_booking", "cancel_case"):
        path.add("R_change")


def load(conn: psycopg.Connection, conversation_id: int) -> tuple[list[dict], list[tuple]]:
    """The records `walk` needs, read with any role that can see the event log."""
    events = [
        {"turn": t, "kind": k, "payload": p}
        for t, k, p in conn.execute(
            "SELECT turn, kind, payload FROM agent_events WHERE conversation_id = %s"
            " ORDER BY turn, seq",
            (conversation_id,),
        )
    ]
    decisions = conn.execute(
        "SELECT kind, status FROM (SELECT a.kind, a.status, a.decided_at FROM approvals a"
        " JOIN cases k ON k.id = a.case_id WHERE k.conversation_id = %(c)s"
        " UNION ALL SELECT 'request', status, decided_at FROM owner_requests"
        " WHERE conversation_id = %(c)s"
        " UNION ALL SELECT 'handoff', decision, decided_at FROM escalations"
        " WHERE conversation_id = %(c)s AND reason NOT LIKE '[owner_permission/%%'"
        " AND NOT (case_id IS NOT NULL AND decided_by = 'owner'))"
        " d WHERE decided_at IS NOT NULL ORDER BY decided_at",
        {"c": conversation_id},
    ).fetchall()
    return events, [tuple(d) for d in decisions]


def conversation_path(conn: psycopg.Connection, conversation_id: int) -> Path:
    return walk(*load(conn, conversation_id))


# ---------------------------------------------------------------- geometry for the template


def _edge_path(a: Node, b: Node) -> tuple[str, float, float]:
    """An orthogonal route from a to b through the gaps between rows, and a label position."""
    if a.row == b.row and abs(a.col - b.col) == 1:  # side by side
        x1, x2 = (a.x + NODE_W, b.x) if b.col > a.col else (a.x, b.x + NODE_W)
        return f"M{x1},{a.cy} H{x2}", (x1 + x2) / 2, a.cy - 5
    if a.col == b.col and b.row == a.row + 1:  # straight down
        return f"M{a.cx},{a.y + NODE_H} V{b.y}", a.cx + 6, (a.y + NODE_H + b.y) / 2 + 4
    if a.col == b.col and b.row > a.row:  # skip rows: run down the left side
        x = a.x - 10
        d = f"M{a.x},{a.cy} H{x} V{b.cy} H{b.x}"
        return d, x - 4, (a.cy + b.cy) / 2
    if a.id == "topic":  # the fan-out to the lanes, above the lane titles
        gap = a.y + NODE_H + 14
        return f"M{a.cx},{a.y + NODE_H} V{gap} H{b.cx} V{b.y}", b.cx, gap - 4
    if b.row > a.row:  # down and across, through the gap above b
        gap = b.y - (ROW_H - NODE_H) / 2
        return f"M{a.cx},{a.y + NODE_H} V{gap} H{b.cx} V{b.y}", (a.cx + b.cx) / 2, gap - 4
    if b.row < a.row:  # back up: across a's row, then up into b
        x1 = a.x + NODE_W if b.col > a.col else a.x
        return f"M{x1},{a.cy} H{b.cx} V{b.y + NODE_H}", (x1 + b.cx) / 2, a.cy - 5
    # same row, further apart: below, through the gap under the row
    gap = a.y + NODE_H + (ROW_H - NODE_H) / 2
    return f"M{a.cx},{a.y + NODE_H} V{gap} H{b.cx} V{b.y + NODE_H}", (a.cx + b.cx) / 2, gap + 11


def diagram(path: Path | None = None) -> dict:
    """Everything the SVG template draws; with a path, lit and dimmed parts."""
    lit = set(path.order) if path else set()
    # Numbered in the order reached; the guard closes every turn, so it is not numbered.
    ordered = [n for n in path.order if not n.startswith("G_")] if path else []
    step_no = {n: i + 1 for i, n in enumerate(ordered)}
    nodes = [
        {"n": n, "lit": n.id in lit, "step": step_no.get(n.id),
         "errors": path.errors.get(n.id, 0) if path else 0}
        for n in NODES
    ]  # fmt: skip
    edges = []
    for e in EDGES:
        d, lx, ly = _edge_path(BY_ID[e.src], BY_ID[e.dst])
        on = e.src in lit and e.dst in lit and not (e.unless and e.unless in lit)
        edges.append({"e": e, "d": d, "lx": lx, "ly": ly, "lit": on})
    lanes = [
        {"x": PAD + a * COL_W - 8, "w": (b - a) * COL_W + NODE_W + 16, "label": label}
        for a, b, label in LANES
    ]
    width = PAD * 2 + 6 * COL_W + NODE_W
    height = BY_ID["G_reply"].y + NODE_H + PAD
    view = (0, 0, width, height)
    if lit:  # the lit part only, for the live view's panel (D33)
        xs = [BY_ID[n].x for n in lit] + [BY_ID[n].x + NODE_W for n in lit]
        ys = [BY_ID[n].y for n in lit] + [BY_ID[n].y + NODE_H for n in lit]
        x0, y0 = max(min(xs) - 60, 0), max(min(ys) - 40, 0)
        view = (x0, y0, min(max(xs) + 60, width) - x0, min(max(ys) + 30, height) - y0)
    return {
        "nodes": nodes, "edges": edges, "lanes": lanes, "width": width, "height": height,
        "view": view,
        "lanes_top": BY_ID["L_read"].y - 30, "lanes_bottom": BY_ID["R_change"].y + NODE_H + 12,
        "guard_top": BY_ID["G_guard"].y - 26, "guard_x": BY_ID["G_guard"].x, "has_path": path is not None, "W": NODE_W,
        "H": NODE_H,
    }  # fmt: skip
