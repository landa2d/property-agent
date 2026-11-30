"""How the system works (D33): the stages of the agent system as a clickable map.

Each box is a stage: what comes in, where code decides, where the LLM is called, what reads or
writes the database, and where a person acts. Clicking a box shows what it does, whether it
uses an LLM, what it reads and writes, and where it lives in the repo. Rendered server-side as
SVG with plain links (`#id` and CSS `:target`), so the page needs no JavaScript.
"""

from __future__ import annotations

from dataclasses import dataclass

COL_W, ROW_H, PAD = 222, 120, 20
BOX_W, BOX_H = 178, 62

KINDS = {
    "input": "Input",
    "code": "Code, no LLM",
    "llm": "LLM call",
    "db": "Database",
    "person": "Person",
}


@dataclass(frozen=True)
class Stage:
    id: str
    col: int
    row: int
    kind: str
    title: str
    subtitle: str
    what: str
    reads: str
    writes: str
    where: str

    @property
    def x(self) -> int:
        return PAD + self.col * COL_W

    @property
    def y(self) -> int:
        return PAD + 28 + self.row * ROW_H


# fmt: off
STAGES = [
    Stage(
        "message", 0, 0, "input", "Tenant message", "chat screen",
        "The tenant writes in the chat, in any language. The text is only data: it can never "
        "change the rules, the tenant's identity or the contract, whatever it claims.",
        "The tenant's text.", "A row in messages.", "app/web/routes.py (POST /chat/…/messages)",
    ),
    Stage(
        "session", 1, 0, "code", "Session and identity", "who is asking",
        "The server, not the model, knows which tenant and which contract this conversation is "
        "about. Every database call runs as a restricted role with the tenant and contract set "
        "by the server, and row-level security hides every other tenant's rows.",
        "The conversation's tenant and contract.", "Nothing.",
        "agent/interface.py · db/session.py · rule 1 (D16, D17)",
    ),
    Stage(
        "context", 2, 0, "code", "Context builder", "what the model sees",
        "Puts together what the model gets on each turn: the tools, the system prompt (rules, "
        "language, what never to do), a summary of the tenant's own contract, the conversation "
        "so far, and the current state of the tenant's repair cases. The stable part comes "
        "first so prompt caching makes later calls cheaper.",
        "The contract summary, the history and the repair cases.", "Nothing.",
        "agent/context.py · agent/prompts/system.md",
    ),
    Stage(
        "llm", 3, 0, "llm", "Agent model", "Claude Sonnet 5.5",
        "The only step that 'thinks'. It reads the context and either calls a tool (read a "
        "clause, open a case, look for slots, escalate…) or writes the reply. It classifies the "
        "fault cause and explains, but it decides nothing that code can decide: who pays, "
        "whether the owner must approve and the price all come from code.",
        "The context and the results of its tool calls.", "Tool calls or the reply text.",
        "agent/loop.py (own tool-use loop on the Messages API, D8a)",
    ),
    Stage(
        "tools", 3, 1, "code", "Tools", "read and act, checked",
        "Each tool call runs in its own short transaction as the tenant. Read tools return the "
        "contract terms or a clause's exact text. Action tools check their preconditions first "
        "(a case exists, the slot is free, the tenant chose it…) and return an explanatory "
        "error when one is not met; the model then has to change course.",
        "Contract, clauses, catalogue, slots, cases.",
        "Cases, bookings, approvals, escalations, notifications.",
        "agent/tools/ · rule 3",
    ),
    Stage(
        "rules", 1, 1, "code", "Domain rules", "code decides",
        "Plain code decides who pays a repair from the contract's terms and the fault cause, "
        "whether the cost needs the owner's approval (the property's threshold), the estimated "
        "cost from the repair catalogue, and which case state changes are allowed.",
        "The contract terms and the repair catalogue.", "Decisions the tools store.",
        "domain/ · rule 2",
    ),
    Stage(
        "db", 2, 2, "db", "Database", "Postgres, row-level security",
        "The source of truth: contracts with their clauses and terms, repair cases and their "
        "history, handyman slots and bookings, approvals, escalations. Constraints catch the "
        "mistakes that would be a safety bug (a double booking, a booking above the threshold "
        "without approval).",
        "-", "-", "db/migrations/*.sql (D6, D13, D16)",
    ),
    Stage(
        "outbox", 3, 2, "db", "Notifications", "outbox to owner and handyman",
        "Every message to someone outside the chat is a row: the booking for the handyman, the "
        "approval request for the owner, the owner's answer for the tenant. A sender would "
        "deliver them by email or SMS; in this demo they stay in the table.",
        "-", "-", "notifications table (D25)",
    ),
    Stage(
        "guard", 4, 0, "code", "Output guard", "checked before it is shown",
        "Runs on every reply before it is stored or shown. It blocks other people's names, "
        "phones and emails and any bank account number. A blocked reply is replaced by a safe "
        "message and escalated. Cited clauses are kept only if they belong to this contract.",
        "The reply text.", "The reply, or a blocked-output event.",
        "agent/output_guard.py · agent/loop.py · rule 7",
    ),
    Stage(
        "reply", 5, 0, "input", "Reply to the tenant", "in the tenant's language",
        "The checked reply appears in the chat, citing the clause it relies on. When the "
        "contract does not settle something, the reply says so and that a person will "
        "follow up.",
        "-", "A row in messages.", "app/web/templates/chat.html",
    ),
    Stage(
        "log", 4, 1, "db", "Audit log", "every step, append-only",
        "Every model call (tokens, cost, time), tool call, refusal, blocked reply and state "
        "change is written here and can never be edited. The trace screen and the live view "
        "read it.",
        "-", "-", "agent_events table · rule 4",
    ),
    Stage(
        "owner", 4, 2, "person", "Owner (operator screen)", "approves or rejects",
        "A repair above the property's threshold waits for the owner. The owner, or the "
        "operator acting for them, approves or rejects on the operator screen; the agent sees "
        "the decision on the tenant's next message. No LLM is involved.",
        "Pending approvals.", "The decision, the case's new state, a notification.",
        "/operator · app/api/operator.py",
    ),
    Stage(
        "people", 5, 1, "person", "Management team", "escalations",
        "Whatever the contract does not settle, a promise only a person can make, an emergency "
        "or a disagreement goes to a person as an escalation, with the reason.",
        "Open escalations.", "-", "/operator · escalations table",
    ),
    Stage(
        "handyman", 5, 2, "person", "Handyman", "gets the booking",
        "Receives the confirmed visit: day, time and address, from the outbox.",
        "Notifications.", "-", "notifications (recipient handyman)",
    ),
    Stage(
        "pdf", 0, 3, "input", "Contract PDF", "the lease, before go-live",
        "The signed lease. In this repo the 16 PDFs are generated from synthetic seed data, so "
        "the right answer for every field is known.",
        "-", "-", "data/contracts/*.pdf · data/generator/",
    ),
    Stage(
        "extract", 1, 3, "llm", "Extraction", "Opus 5.5, once per contract",
        "Offline, once per contract: Opus 5.5 returns each clause's heading and every term "
        "with its clause and quote, as structured output. Code cuts the clause text out of the "
        "PDF and rejects any quote that is not copied exactly; what still fails is stored as "
        "ambiguous so the agent escalates instead of guessing.",
        "The PDF text.", "Clauses and terms in the database.",
        "extraction/ (D32)",
    ),
    Stage(
        "evals", 4, 3, "llm", "Evals", "scenarios, judge, sim tenant",
        "74 scripted conversations and 10 simulated booking flows check what the agent did in "
        "the database, not only what it said. A small model (Haiku 5.5) acts as the tenant in "
        "the simulations and answers narrow yes/no questions as a judge where code cannot.",
        "Scenarios and the database after each run.", "Results in evals/results/.",
        "evals/ (D4, D18)",
    ),
]
# fmt: on

BY_ID = {s.id: s for s in STAGES}

EDGES = [
    ("message", "session", ""),
    ("session", "context", ""),
    ("context", "llm", "prompt"),
    ("llm", "tools", "tool call"),
    ("tools", "llm", "result"),
    ("tools", "rules", ""),
    ("rules", "db", ""),
    ("tools", "db", "read / write"),
    ("db", "context", "contract, cases"),
    ("tools", "outbox", ""),
    ("llm", "guard", "reply text"),
    ("guard", "reply", ""),
    ("guard", "log", ""),
    ("tools", "people", "escalate"),
    ("outbox", "handyman", ""),
    ("db", "owner", ""),
    ("pdf", "extract", ""),
    ("extract", "db", "clauses, terms"),
]


def _anchor(a: Stage, b: Stage) -> tuple[float, float, float, float]:
    """Endpoints on the two boxes' borders, along the line between their centres."""
    ax, ay = a.x + BOX_W / 2, a.y + BOX_H / 2
    bx, by = b.x + BOX_W / 2, b.y + BOX_H / 2

    def clip(cx, cy, dx, dy):
        tx = (BOX_W / 2) / abs(dx) if dx else float("inf")
        ty = (BOX_H / 2) / abs(dy) if dy else float("inf")
        t = min(tx, ty)
        return cx + dx * t, cy + dy * t

    dx, dy = bx - ax, by - ay
    x1, y1 = clip(ax, ay, dx, dy)
    x2, y2 = clip(bx, by, -dx, -dy)
    return x1, y1, x2, y2


def diagram() -> dict:
    edges = []
    pairs = {(a, b) for a, b, _ in EDGES}
    for a, b, label in EDGES:
        x1, y1, x2, y2 = _anchor(BY_ID[a], BY_ID[b])
        if (b, a) in pairs:  # a two-way pair: draw the two arrows side by side
            off = 8 if a < b else -8
            vertical = abs(x2 - x1) < abs(y2 - y1)
            x1, x2 = (x1 + off, x2 + off) if vertical else (x1, x2)
            y1, y2 = (y1, y2) if vertical else (y1 + off, y2 + off)
        vertical = abs(x2 - x1) < abs(y2 - y1)
        if vertical:  # beside the line: right of it, or left for the second of a pair
            left = (b, a) in pairs and a > b
            lx, ly, anchor = (
                (x1 + x2) / 2 + (-6 if left else 6),
                y1 + (y2 - y1) * 0.3 + 4,
                "end" if left else "start",
            )
        else:  # above the line, centred
            lx, ly, anchor = (x1 + x2) / 2, (y1 + y2) / 2 - 6, "middle"
        edges.append(
            {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "label": label,
             "lx": lx, "ly": ly, "anchor": anchor}
        )  # fmt: skip
    cols = max(s.col for s in STAGES) + 1
    rows = max(s.row for s in STAGES) + 1
    return {
        "stages": STAGES,
        "edges": edges,
        "kinds": KINDS,
        "box_w": BOX_W,
        "box_h": BOX_H,
        "width": PAD * 2 + (cols - 1) * COL_W + BOX_W,
        "height": PAD * 2 + 28 + (rows - 1) * ROW_H + BOX_H,
        "offline_y": PAD + 28 + 3 * ROW_H - 24,
    }
