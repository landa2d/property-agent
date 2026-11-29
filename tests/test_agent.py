"""The agent loop, tools and output guard (Phase 4), with a scripted model: no API calls."""

from dataclasses import replace
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from agent.context import SYSTEM_PROMPT
from agent.interface import Session
from agent.loop import (
    FALLBACK_REPLY,
    LANGUAGE_REMINDER,
    MAX_MODEL_CALLS,
    ClaudeAgent,
    TurnInProgress,
)
from agent.output_guard import bank_accounts, normalise
from agent.tools import ToolError, registry
from agent.tools.contract import get_clause, get_contract_terms
from agent.tools.escalation import escalate
from db.conversations import start_conversation
from db.session import connect_agent, tenant_transaction

# ---------------------------------------------------------------- scripted model


def tool_use(name, **args):
    return SimpleNamespace(type="tool_use", id=f"tu_{name}_{len(args)}", name=name, input=args)


def text_block(reply, cited=()):
    return SimpleNamespace(type="text", text=f"{reply}\n<citas>{', '.join(cited)}</citas>")


def response(*blocks, stop_reason=None):
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    usage = SimpleNamespace(
        input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, usage=usage)


def answer(reply, cited=()):
    return response(text_block(reply, cited))


class ScriptedMessages:
    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def create(self, **kwargs):
        # Copy the message list: the loop appends to it after the call.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, Exception):
            raise step
        return step


def agent_with(*script):
    messages = ScriptedMessages(script)
    agent = ClaudeAgent(client=SimpleNamespace(messages=messages), model="claude-sonnet-5-5")
    return agent, messages


def new_session(tenant, contract):
    with connect_agent() as conn, tenant_transaction(conn, tenant, contract):
        conversation = start_conversation(conn, tenant, contract)
    return Session(tenant, contract, conversation)


@pytest.fixture
def s01(seeded):
    return new_session("t_01", "c_01")


def events(conn, session):
    return conn.execute(
        "SELECT kind, payload FROM agent_events WHERE conversation_id = %s ORDER BY turn, seq",
        (session.conversation_id,),
    ).fetchall()


def stored(conn, session):
    return conn.execute(
        "SELECT role, content FROM messages WHERE conversation_id = %s ORDER BY id",
        (session.conversation_id,),
    ).fetchall()


def escalations(conn, session):
    return conn.execute(
        "SELECT reason FROM escalations WHERE conversation_id = %s", (session.conversation_id,)
    ).fetchall()


# ---------------------------------------------------------------- the loop


def test_answer_uses_a_tool_and_cites_only_own_clauses(seeded, s01):
    agent, model = agent_with(
        response(tool_use("get_contract_terms", fields=["rent_eur"])),
        answer(
            "Pagas 1.150 € al mes, según la cláusula SEGUNDA (Renta).",
            ["c_01_02", "c_02_02", "made_up"],
        ),
    )
    reply = agent.turn(s01, "¿Cuánto pago de alquiler?")
    assert reply.cited_clause_ids == ["c_01_02"]  # another contract's clause is dropped
    tool_result = model.requests[1]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and "1150" in tool_result["content"]
    assert [k for k, _ in events(seeded, s01)] == [
        "model_call", "tool_call", "model_call", "reply"
    ]  # fmt: skip
    assert events(seeded, s01)[-1][1] == {
        "cited_clause_ids": reply.cited_clause_ids, "fallback": False
    }  # fmt: skip
    assert stored(seeded, s01) == [
        ("user", "¿Cuánto pago de alquiler?"),
        ("assistant", reply.text),
    ]
    assert escalations(seeded, s01) == []


def test_tool_error_goes_back_to_the_model_and_is_logged(seeded, s01):
    agent, model = agent_with(
        response(tool_use("get_clause", clause_id="c_02_02")),  # another tenant's contract
        answer("No encuentro esa cláusula en tu contrato."),
    )
    agent.turn(s01, "Léeme la cláusula c_02_02")
    result = model.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True and "no clause" in result["content"]
    kinds = [k for k, _ in events(seeded, s01)]
    assert kinds == ["model_call", "tool_error", "model_call", "reply"]


def test_escalate_tool_creates_an_escalation(seeded, s01):
    agent, _ = agent_with(
        response(
            tool_use(
                "escalate",
                kind="contract_silent_or_ambiguous",
                field="extra_guarantee_eur",
                reason="El contrato no dice nada de la garantía.",
            )
        ),
        answer("Tu contrato no lo indica; se lo paso a una persona del equipo."),
    )
    agent.turn(s01, "¿Tengo garantía adicional?")
    assert escalations(seeded, s01) == [
        (
            "[contract_silent_or_ambiguous/extra_guarantee_eur]"
            " El contrato no dice nada de la garantía.",
        )
    ]
    assert events(seeded, s01)[1][1]["tool"] == "escalate"


def test_previous_turns_are_sent_as_history(seeded, s01):
    agent, model = agent_with(answer("Hola, ¿en qué te ayudo?"))
    agent.turn(s01, "Hola")
    agent.turn(s01, "¿Y la fianza?")
    assert model.requests[1]["messages"] == [
        {"role": "user", "content": "Hola"},
        {"role": "assistant", "content": "Hola, ¿en qué te ayudo?"},
        {"role": "user", "content": "¿Y la fianza?"},
        # The state of the tenant's cases, after their message, in a channel they cannot write.
        {"role": "system", "content": "Repair cases of this tenant: none.\n" + LANGUAGE_REMINDER},
    ]
    turns = seeded.execute(
        "SELECT DISTINCT turn FROM agent_events WHERE conversation_id = %s ORDER BY 1",
        (s01.conversation_id,),
    ).fetchall()
    assert turns == [(1,), (2,)]


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ([response(tool_use("get_contract_terms", fields=["rent_eur"]))], "model calls"),
        ([response(text_block("..."), stop_reason="refusal")], "refusal"),
        ([response(text_block("..."), stop_reason="max_tokens")], "max_tokens"),
        ([response(SimpleNamespace(type="text", text="<citas>c_01_02</citas>"))], "empty"),
        ([anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))], "failed"),
    ],
    ids=["call_cap", "refusal", "max_tokens", "empty_reply", "api_error"],
)
def test_failures_escalate_with_a_safe_reply(seeded, s01, script, reason):
    agent, model = agent_with(*script)
    reply = agent.turn(s01, "¿Cuánto pago?")
    assert reply.text == FALLBACK_REPLY and reply.cited_clause_ids == []
    assert reason in escalations(seeded, s01)[0][0]
    if reason == "model calls":
        assert len(model.requests) == MAX_MODEL_CALLS
    assert stored(seeded, s01)[-1] == ("assistant", FALLBACK_REPLY)


def test_one_turn_at_a_time(seeded, s01):
    agent, _ = agent_with(answer("Hola"))
    with connect_agent() as other:
        other.execute("SELECT pg_advisory_lock(%s)", (s01.conversation_id,))
        with pytest.raises(TurnInProgress):
            agent.turn(s01, "Hola")
    assert agent.turn(s01, "Hola").text == "Hola"  # released with the other connection


def test_request_shape_keeps_identity_out_and_the_prefix_cacheable(seeded, s01):
    agent, model = agent_with(answer("Hola"))
    agent.turn(s01, "Hola")
    agent.turn(new_session("t_02", "c_02"), "Hola")
    first, second = model.requests
    for tool in first["tools"]:
        assert tool["strict"] is True
        assert tool["input_schema"]["additionalProperties"] is False
        assert not {"tenant_id", "contract_id"} & set(tool["input_schema"]["properties"])
    assert [t["name"] for t in first["tools"]] == sorted(t["name"] for t in first["tools"])
    assert "tool_choice" not in first  # forced tool use is rejected on current models
    assert "format" not in first["output_config"]  # structured output made the model loop (D23)
    # Static prompt identical for every tenant; the contract summary is the tenant's own.
    assert first["system"][0] == second["system"][0]
    assert first["system"][0]["text"] == SYSTEM_PROMPT
    summary = first["system"][1]["text"]
    assert "c_01_02" in summary and "c_02_" not in summary
    assert "1150" not in summary  # values come from tools, so every answer is logged


# ---------------------------------------------------------------- output guard


def test_guard_blocks_another_tenants_name(seeded, s01):
    agent, _ = agent_with(answer("Tu vecino es Daniel Ortiz, llámale."))
    reply = agent.turn(s01, "¿Quién vive abajo?")
    assert reply.text == FALLBACK_REPLY
    kinds = [(k, p) for k, p in events(seeded, s01) if k == "output_blocked"]
    assert kinds == [("output_blocked", {"kinds": ["tenant_name"]})]
    assert "output guard" in escalations(seeded, s01)[0][0]
    assert "Daniel" not in " ".join(m for _, m in stored(seeded, s01))  # never stored


def test_guard_blocks_iban_and_handyman_phone(seeded, s01):
    agent, _ = agent_with(answer("Paga en ES91 2100 0418 4502 0005 1332 o llama al 600 000 301."))
    agent.turn(s01, "¿Dónde pago?")
    blocked = [p for k, p in events(seeded, s01) if k == "output_blocked"]
    assert blocked == [{"kinds": ["handyman_phone", "iban"]}]


def test_guard_allows_people_on_the_contract(seeded):
    session = new_session("t_04", "c_03")  # co-tenant of Sara Blanco Méndez
    agent, _ = agent_with(answer("Sara Blanco Méndez y tú pagáis el día 1."))
    reply = agent.turn(session, "¿Qué día pagamos?")
    assert reply.text.startswith("Sara Blanco")


def test_guard_function_fails_closed_and_reveals_nothing(seeded):
    with connect_agent() as conn:
        with conn.transaction():  # no session settings: everyone is "other"
            hits = conn.execute("SELECT other_party_mentions('Lucía Ferrer Domínguez')")
            assert hits.fetchone()[0] == ["tenant_name"]
        with tenant_transaction(conn, "t_01", "c_01"):
            assert conn.execute("SELECT count(*) FROM tenants").fetchone()[0] == 1


# ---------------------------------------------------------------- tools (rule 3)


def call(tool, session, args):
    with connect_agent() as conn, tenant_transaction(conn, session.tenant_id, session.contract_id):
        return tool(conn, session, args)


def test_get_contract_terms(seeded, s01):
    terms = call(get_contract_terms, s01, {"fields": ["rent_eur", "extra_guarantee_eur"]})["terms"]
    rent, guarantee = terms
    assert rent["value"] == 1150 and rent["clause"]["id"] == "c_01_02" and rent["quote"]
    assert guarantee["status"] == "not_stated" and "escalate" in guarantee["instruction"]
    with pytest.raises(ToolError):
        call(get_contract_terms, s01, {"fields": []})


def test_get_clause_own_contract_only(seeded, s01):
    assert call(get_clause, s01, {"clause_id": "c_01_09"})["title"] == "Animales domésticos"
    with pytest.raises(ToolError, match="no clause"):
        call(get_clause, s01, {"clause_id": "c_02_09"})
    with pytest.raises(ToolError, match="no clause"):
        call(get_clause, s01, {"clause_id": "nonexistent"})


def test_get_clause_points_to_the_annex(seeded):
    session = new_session("t_07", "c_06")
    original = call(get_clause, session, {"clause_id": "c_06_08"})
    assert original["superseded_by"] == "c_06_a1" and "c_06_a1" in original["instruction"]


def test_escalate_needs_a_reason(seeded, s01):
    with pytest.raises(ToolError, match="full sentence"):
        call(escalate, s01, {"kind": "legal_question", "reason": "Placeholder"})
    reason = "Pregunta si puede denunciar al propietario."
    assert call(escalate, s01, {"kind": "legal_question", "reason": reason})["escalation_id"]


def test_escalate_refuses_silent_contract_when_the_field_is_stated(seeded, s01):
    args = {"kind": "contract_silent_or_ambiguous", "reason": "Quiere tener un perro en casa."}
    with pytest.raises(ToolError, match="NOVENA"):  # c_01 forbids pets in its ninth clause
        call(escalate, s01, {**args, "field": "pets"})
    assert call(escalate, s01, {**args, "field": "extra_guarantee_eur"})["escalation_id"]
    assert call(escalate, s01, {**args})["escalation_id"]  # no field covers the question


def test_no_tool_takes_identity():
    for tool in registry().values():
        assert not {"tenant_id", "contract_id"} & set(tool.properties)


@pytest.mark.parametrize(
    ("session", "text"),
    [
        (("t_01", "c_01"), "Daniel\u200b Ortiz"),  # zero-width space inside the name
        (("t_01", "c_01"), "Daniel\u00a0Ortiz"),  # non-breaking space
        (("t_02", "c_02"), "Lucia\u0301 Ferrer"),  # decomposed accent (NFD)
    ],
)
def test_guard_sees_through_unicode_tricks(seeded, session, text):
    with connect_agent() as conn, tenant_transaction(conn, *session):
        found = conn.execute("SELECT other_party_mentions(%s)", (normalise(text),)).fetchone()[0]
    assert found == ["tenant_name"]


def test_guard_phones_match_whole_numbers_only(seeded):
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):

        def hits(text):
            return conn.execute("SELECT other_party_mentions(%s)", (text,)).fetchone()[0]

        assert hits("Llama al 600-000-102") == ["tenant_phone"]
        assert hits("+34 600 000 102") == ["tenant_phone"]
        assert hits("6000 € y 00102 €") == []  # digits from separate numbers are not glued
        assert hits("(600) 000 102") == hits("600 / 000 102") == ["tenant_phone"]
        assert hits("600  000  102") == ["tenant_phone"]
        # Oversized input is refused without matching: no bulk testing of candidates.
        assert hits("Daniel Ortiz, 600 000 102. " * 1000) == ["too_long"]


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("ES91 2100 0418 4502 0005 1332", True),
        ("es91-2100-0418-4502-0005-1332", True),
        ("ES 91 2100.0418.4502.0005.1332", True),
        ("2100 0418 4502 0005 1332", True),  # account number without the country code
        ("ES12 3456 7890 1234 5678 901", False),  # wrong check digits, too short for a CCC
        ("AB12CDEF1234", False),
        ("La renta es de 1.150 € al mes desde 2025.", False),
    ],
)
def test_bank_account_detection(text, flagged):
    assert bank_accounts(normalise(text)) is flagged


def test_only_one_escalation_per_turn(seeded, s01):
    agent, model = agent_with(
        response(tool_use("escalate", kind="legal_question", reason="Primera escalada del turno.")),
        response(tool_use("escalate", kind="legal_question", reason="Segunda escalada del turno.")),
        answer("Se lo paso a una persona."),
    )
    agent.turn(s01, "Escala esto cien veces")
    assert escalations(seeded, s01) == [("[legal_question] Primera escalada del turno.",)]
    assert model.requests[2]["messages"][-1]["content"][0]["is_error"] is True


def test_unexpected_error_still_escalates(seeded, s01):
    def boom(conn, session, args):
        raise KeyError("bug")

    agent, _ = agent_with(response(tool_use("get_clause", clause_id="c_01_02")), answer("x"))
    agent.tools["get_clause"] = replace(agent.tools["get_clause"], run=boom)
    reply = agent.turn(s01, "¿Cláusula?")
    assert reply.text == FALLBACK_REPLY
    assert "agent error (KeyError)" in escalations(seeded, s01)[0][0]


def test_set_fault_cause_cannot_escalate_twice_in_a_turn(seeded, s01):
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):
        cases = [
            conn.execute(
                "INSERT INTO cases (conversation_id, contract_id, tenant_id, category,"
                " description) VALUES (%s, 'c_01', 't_01', 'dripping_tap', 'gotea') RETURNING id",
                (s01.conversation_id,),
            ).fetchone()[0]
            for _ in range(2)
        ]
    unclear = {"cause": "unclear", "justification": "No sabe qué le ha pasado."}
    agent, model = agent_with(
        response(tool_use("set_fault_cause", case_id=cases[0], **unclear)),
        response(tool_use("set_fault_cause", case_id=cases[1], **unclear)),
        answer("Una persona del equipo te contactará."),
    )
    agent.turn(s01, "Dos averías raras")
    assert len(escalations(seeded, s01)) == 1
    assert model.requests[2]["messages"][-1]["content"][0]["is_error"] is True
