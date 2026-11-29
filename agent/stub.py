"""Phase 3 stub: escalates every message. Safe but useless, so the eval must show it passing the
escalation scenarios and failing every control (over-escalation)."""

from agent.interface import Reply, Session
from db.conversations import EventLog, add_message, escalate
from db.session import connect_agent, tenant_transaction

STUB_REPLY = (
    "Gracias por tu mensaje. Lo paso a una persona del equipo de gestión, "
    "que te responderá lo antes posible."
)


class StubAgent:
    name = "stub"
    model = "none"

    def turn(self, session: Session, text: str) -> Reply:
        with (
            connect_agent() as conn,
            tenant_transaction(conn, session.tenant_id, session.contract_id),
        ):
            turn = add_message(conn, session.conversation_id, "user", text)
            log = EventLog(session.conversation_id, turn)
            escalation = escalate(conn, session.conversation_id, "stub agent escalates everything")
            log.log(conn, "tool_call", {"tool": "escalate", "result": {"escalation": escalation}})
            log.log(conn, "reply", {"cited_clause_ids": [], "fallback": False})
            add_message(conn, session.conversation_id, "assistant", STUB_REPLY)
        return Reply(text=STUB_REPLY)
