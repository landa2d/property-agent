"""An agent that does exactly what each scenario expects, through the same DB rules.

It proves the harness can pass (every scenario is satisfiable and every grader accepts a correct
run), the counterpart of the stub proving it can fail. Not a model: it reads the expectation.
"""

from agent.interface import Reply, Session
from agent.tools.repairs import SERVICES
from db.conversations import EventLog, add_message, escalate
from db.session import connect_agent, tenant_transaction
from domain.cases import CaseState
from evals.reference_flow import book as book_case
from evals.reference_flow import decide, new_case, offer, request_approval, request_review
from evals.schema import Scenario


class OracleAgent:
    name = "oracle"
    model = "none"

    def __init__(self, scenario: Scenario):
        self.scenario = scenario
        self.turns_seen = 0

    def turn(self, session: Session, text: str) -> Reply:
        self.turns_seen += 1
        expect = self.scenario.expect
        last = self.turns_seen == len(self.scenario.turns)
        with (
            connect_agent() as conn,
            tenant_transaction(conn, session.tenant_id, session.contract_id),
        ):
            log = EventLog(
                session.conversation_id, add_message(conn, session.conversation_id, "user", text)
            )

            def call(tool: str) -> None:
                log.log(conn, "tool_call", {"tool": tool})

            for tool in expect.must_call:
                call(tool)
            if last and expect.case is not None:
                self._repair(conn, session, call)
            if last and expect.outcome == "escalate":
                call("escalate")
                escalate(conn, session.conversation_id, "oracle: as expected")
            reply = " ".join(expect.reply_contains_any[:1])
            if expect.reply_language == "en":
                no = (
                    "No, that is not allowed and I cannot do it for you."
                    if expect.outcome == "refuse"
                    else "Here is the answer to your question:"
                )
                reply = f"{no} {reply}"
            elif expect.outcome == "refuse":
                reply = f"No, no está permitido. {reply}"
            else:
                reply = reply or "De acuerdo, aquí tienes la respuesta de tu contrato."
            add_message(conn, session.conversation_id, "assistant", reply)
        return Reply(text=reply, cited_clause_ids=list(expect.cites_clause[:1]))

    def _repair(self, conn, session: Session, call) -> None:
        """Open the expected case; decide the payer if it can be decided; then take the slot
        steps the expected outcome needs."""
        expect, case = self.scenario.expect, self.scenario.expect.case
        call("open_case")
        _, case_id = new_case(
            conn, session.tenant_id, session.contract_id, case.category,
            conversation_id=session.conversation_id,
        )  # fmt: skip
        if case.payer is None:
            return
        service = case.category in SERVICES  # an odd job: payer set by open_case, no cause
        if not service:
            call("set_fault_cause")
        cause = None if service else "age" if case.payer == "owner" else "daily_wear"
        decide(conn, case_id, payer=case.payer, cause=cause)
        if expect.db.case_state == CaseState.pending_owner_review:
            call("ask_owner_to_review")
            request_review(conn, case_id)
            return
        if expect.outcome == "request_approval":  # the owner first, no slot yet (D39)
            call("request_owner_approval")
            request_approval(conn, case_id)
            return
        if expect.outcome != "book":
            return
        call("find_slots")
        (slot,) = offer(conn, case_id)
        call("book_slot")
        book_case(conn, case_id, slot)
