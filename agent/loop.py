"""The agent loop on the Messages API (SPEC §6.1, D8a, D17).

One turn: store the tenant message, build the context, call the model, run each requested tool
in its own short tenant transaction, repeat until the model answers, run the output guard,
store the reply. Every model call, tool call, tool error, blocked output and reply is logged
(rule 4). Anything that goes wrong ends in an escalation and a safe reply, never in silence.

The history inside a turn is append-only (assistant content is sent back verbatim, thinking
included), so prompt caching and preserved thinking keep working. Earlier turns come back from
the DB as plain text, without thinking blocks.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress

import anthropic
import psycopg

from agent.context import case_status, contract_summary, history, system_blocks, team_messages
from agent.interface import Reply, Session
from agent.output_guard import violations
from agent.pricing import cost_usd
from agent.tools import ToolError, registry
from app.config import get_settings
from db.conversations import EventLog, add_message, escalate
from db.session import connect_agent, tenant_transaction

MAX_MODEL_CALLS = 12  # per turn; hitting it escalates (SPEC §6.1)
MAX_TOKENS = 4096
# Tools that can escalate; after a turn's first escalation they are refused (D21, D25).
ESCALATING_TOOLS = ("escalate", "open_case", "set_fault_cause", "ask_owner_permission")
# The reply ends with the clauses it relies on: <citas>c_01_02, c_01_09</citas>. Code reads and
# removes the line. (Structured output made the model loop on tool calls instead of answering:
# D23.)
CITATIONS = re.compile(r"<citas>(.*?)</citas>", re.DOTALL)
# Fixed, so it cannot follow the tenant's language (D29): Spanish, then English.
FALLBACK_REPLY = (
    "Perdona, ahora mismo no puedo darte una respuesta. He pasado tu consulta a una persona "
    "del equipo de gestión, que te contestará lo antes posible.\n\n"
    "Sorry, I cannot answer right now. I have passed your question to a person from the "
    "management team, who will reply as soon as possible."
)

LANGUAGE_REMINDER = (
    "Write your reply to the tenant in the language of their last message, whatever language "
    "the contract, the tools or earlier turns use."
)
# A turn started by a system notice, not by the tenant (D38): the owner answered, say so.
EVENT_INSTRUCTION = (
    "This turn has no new message from the tenant: the system opened it because something "
    "changed in their repair cases. Tell the tenant briefly what changed and what happens next, "
    "taking the facts from the repair cases above, which are the source of truth. If the case "
    "now needs a visit (the owner approved the cost, or now pays), call find_slots and offer "
    "the slots so the tenant can pick one; booking, cancelling or opening anything waits for "
    "the tenant's next message. If the owner rejected a cost, the notice says what you may "
    "offer; the management team already has it, so do not escalate it again. Ask nothing you "
    "do not need. Write in the language of the tenant's own last message."
)
# In a turn the system opened, only what reads or offers: no action without the tenant (D38).
EVENT_TOOLS = frozenset({"get_contract_terms", "get_clause", "find_slots", "escalate"})
NOTIFY_WAIT_S = 90  # a notice waits this long for a tenant turn in progress to end

Tx = Callable[[], AbstractContextManager[psycopg.Connection]]


class TurnInProgress(Exception):
    """Another turn of the same conversation is still running (D17)."""


class ClaudeAgent:
    name = "claude"

    def __init__(self, client: anthropic.Anthropic | None = None, model: str | None = None):
        settings = get_settings()
        self.client = client or anthropic.Anthropic()
        self.model = model or settings.agent_model
        self.effort = settings.agent_effort
        self.tools = registry()
        self.tool_definitions = [t.definition() for t in self.tools.values()]

    def turn(self, session: Session, text: str) -> Reply:
        return self._locked(session, text, "user")

    def notify(self, session: Session, notice: str, wait_s: float = NOTIFY_WAIT_S) -> Reply:
        """Tell the tenant about a change they did not ask about (the owner answered, D38).
        The notice is stored as a system message the tenant cannot write; the turn runs like
        any other (tools, output guard, log). Waits for a tenant turn in progress."""
        deadline = time.monotonic() + wait_s
        while True:
            try:
                return self._locked(session, notice, "event")
            except TurnInProgress:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)

    def _locked(self, session: Session, text: str, role: str) -> Reply:
        with connect_agent() as conn:
            # Session-level lock on the turn's own connection: held across the turn's short
            # transactions, released at the end or when the connection drops.
            locked = conn.execute(
                "SELECT pg_try_advisory_lock(%s)", (session.conversation_id,)
            ).fetchone()[0]
            if not locked:
                raise TurnInProgress("still answering the previous message")
            try:
                return self._turn(conn, session, text, role)
            finally:
                with suppress(psycopg.Error):  # a dead connection has released it already
                    conn.execute("SELECT pg_advisory_unlock(%s)", (session.conversation_id,))

    def _turn(
        self, conn: psycopg.Connection, session: Session, text: str, role: str = "user"
    ) -> Reply:
        def tx():
            return tenant_transaction(conn, session.tenant_id, session.contract_id)

        with tx():
            turn = add_message(conn, session.conversation_id, role, text)
        log = EventLog(session.conversation_id, turn)
        try:
            with tx():
                summary = contract_summary(conn, session)
                messages = history(conn, session)
                # After the tenant's message: the state now, in a channel the tenant cannot
                # write (a mid-conversation system message keeps the cached prefix intact).
                # The language reminder sits next to the latest message, where it is not lost
                # after a long contract summary in Spanish and several tool results (D29).
                # What the system and the team say travels only in this channel (D38 review).
                parts = [case_status(conn, session), team_messages(conn, session)]
                if role == "event":
                    parts += [f"System notice that opened this turn: {text}", EVENT_INSTRUCTION]
                else:
                    parts.append(LANGUAGE_REMINDER)
                status = "\n".join(p for p in parts if p)
                messages.append({"role": "system", "content": status})
            reply, failure = self._loop(
                conn, tx, log, session, system_blocks(summary), messages, event=role == "event"
            )
        except Exception as e:  # anything unexpected still ends in an escalation (D21)
            reply, failure = None, f"agent error ({type(e).__name__})"

        with tx():
            if reply is not None:
                blocked = violations(conn, reply.text)
                if blocked:
                    log.log(conn, "output_blocked", {"kinds": blocked})
                    reply, failure = None, f"output guard blocked a reply ({', '.join(blocked)})"
            if reply is None:
                escalation_id = escalate(conn, session.conversation_id, failure)
                log.log(
                    conn,
                    "tool_call",
                    {
                        "tool": "escalate",
                        "by": "loop",
                        "input": {"reason": failure},
                        "result": {"escalation_id": escalation_id},
                    },
                )
                reply = Reply(FALLBACK_REPLY)
            log.log(conn, "reply", {"cited_clause_ids": reply.cited_clause_ids,
                                    "fallback": failure != ""})  # fmt: skip
            add_message(conn, session.conversation_id, "assistant", reply.text)
        return reply

    def _loop(
        self, conn, tx: Tx, log: EventLog, session: Session, system: list, messages: list,
        event: bool = False,
    ) -> tuple[Reply | None, str]:  # fmt: skip
        """The model's final reply, or None and the reason to escalate."""
        escalated = False
        for call in range(1, MAX_MODEL_CALLS + 1):
            started = time.monotonic()
            try:
                response = self.client.messages.create(
                    model=self.model,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    tools=self.tool_definitions,
                    messages=messages,
                    output_config={"effort": self.effort},
                    cache_control={"type": "ephemeral"},  # moves forward as the turn grows
                )
            except anthropic.APIError as e:
                error = f"{type(e).__name__}: {e}"[:500]
                with tx():
                    log.log(conn, "model_call", {"model": self.model, "call": call, "error": error})
                return None, f"model call failed ({type(e).__name__})"
            usage = response.usage
            with tx():
                log.log(
                    conn,
                    "model_call",
                    {
                        "model": self.model,
                        "call": call,
                        "stop_reason": response.stop_reason,
                        "tools": [b.name for b in response.content if b.type == "tool_use"],
                    },
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_input_tokens,
                    cost_usd=cost_usd(self.model, usage),
                    latency_ms=round((time.monotonic() - started) * 1000),
                )
            if response.stop_reason == "tool_use":
                results = []
                for block in (b for b in response.content if b.type == "tool_use"):
                    # One escalation per turn, whichever tool would make it (D21, D25).
                    once = block.name in ESCALATING_TOOLS and escalated
                    results.append(
                        self._run_tool(conn, tx, log, session, block, refuse=once, event=event)
                    )
                    ok = not results[-1].get("is_error")
                    # set_fault_cause escalates by itself when a person must decide the payer
                    escalated |= ok and (
                        block.name == "escalate" or '"escalated": true' in results[-1]["content"]
                    )
                messages.append({"role": "assistant", "content": response.content})
                messages.append({"role": "user", "content": results})
                continue
            if response.stop_reason != "end_turn":  # refusal, max_tokens, ...
                return None, f"model stopped without a reply ({response.stop_reason})"
            return self._final(conn, tx, session, response)
        return None, f"no reply after {MAX_MODEL_CALLS} model calls"

    def _final(self, conn, tx: Tx, session: Session, response) -> tuple[Reply | None, str]:
        text = "".join(b.text for b in response.content if b.type == "text")
        cited = [
            c.strip()
            for found in CITATIONS.findall(text)
            for c in re.split(r"[,\s]+", found)
            if c.strip()
        ]
        reply = CITATIONS.sub("", text).strip()
        if not reply:
            return None, "empty model reply"
        with tx():  # keep only clauses of this contract
            valid = {
                r[0]
                for r in conn.execute(
                    "SELECT id FROM clauses WHERE id = ANY(%s) AND contract_id = %s",
                    (cited, session.contract_id),
                )
            }
        return Reply(reply, [c for c in dict.fromkeys(cited) if c in valid]), ""

    def _run_tool(
        self, conn, tx: Tx, log: EventLog, session: Session, block, refuse: bool = False,
        event: bool = False,
    ) -> dict:  # fmt: skip
        name, args = block.name, dict(block.input)
        tool = self.tools.get(name)
        try:
            if tool is None:
                raise ToolError(f"There is no tool called {name!r}.")
            if event and name not in EVENT_TOOLS:
                raise ToolError(
                    "The system opened this turn, not the tenant: nothing is booked, cancelled"
                    " or opened without the tenant's choice. Nothing was done. Tell the tenant"
                    " what changed; they can ask for it in their next message."
                )
            if refuse and name != "escalate":  # it might escalate: wait a turn
                raise ToolError(
                    "This turn already escalated. Do this in the next turn: nothing was done"
                    " and no person has it yet. Now reply to the tenant."
                )
            if refuse:  # one escalation per turn: injected text cannot flood the queue
                raise ToolError("Already escalated in this turn. Now reply to the tenant.")
            with tx():
                result = tool.run(conn, session, args)
                log.log(conn, "tool_call", {"tool": name, "input": args, "result": result})
            content = json.dumps(result, ensure_ascii=False, default=str)
            return {"type": "tool_result", "tool_use_id": block.id, "content": content}
        except ToolError as e:
            error, detail = str(e), None
        except psycopg.Error as e:  # a DB rule refused it; the model gets no internals
            error = "The action was refused by the system. Do not retry it; escalate."
            detail = f"{type(e).__name__}: {e}"[:500]
        payload = {"tool": name, "input": args, "error": error, "detail": detail}
        with tx():
            log.log(conn, "tool_error", payload)
        return {"type": "tool_result", "tool_use_id": block.id, "content": error, "is_error": True}
