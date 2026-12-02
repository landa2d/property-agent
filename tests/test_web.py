"""The three screens (SPEC §9, D9, D26): chat with progress, trace, operator inbox."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from agent.stub import STUB_REPLY, StubAgent
from app.api.conversations import get_agent
from app.config import get_settings
from app.main import app
from tests.test_agent import agent_with, answer, response, tool_use

HX = {"HX-Request": "true"}
NOWHERE = "00000000-0000-4000-8000-000000000000"


@pytest.fixture
def client(seeded):
    app.dependency_overrides[get_agent] = StubAgent
    yield TestClient(app, base_url="http://localhost")
    app.dependency_overrides.clear()


def start(client, tenant="t_01", contract="c_01") -> str:
    r = client.post("/chat", data={"tenant_id": tenant, "contract_id": contract}, headers=HX)
    assert r.status_code == 204
    return r.headers["HX-Redirect"].rsplit("/", 1)[1]


def internal_id(conn, public_id) -> int:
    return conn.execute(
        "SELECT id FROM conversations WHERE public_id = %s", (public_id,)
    ).fetchone()[0]


def say(client, public_id, text) -> str:
    sent = client.post(f"/chat/{public_id}/messages", data={"text": text}, headers=HX)
    assert sent.status_code == 200, sent.text
    # TestClient runs the background turn before returning; the next poll sees the reply.
    after = int(sent.text.split("after=", 1)[1].split("&", 1)[0])
    return client.get(f"/chat/{public_id}/progress", params={"after": after}).text


# ---------------------------------------------------------------- chat


def test_picker_lists_tenants_and_starts_a_conversation(client, seeded):
    page = client.get("/chat").text
    assert "Lucía Ferrer Domínguez" in page and "c_01" in page and 'lang="es"' in page
    public_id = start(client)
    assert seeded.execute(
        "SELECT tenant_id, contract_id FROM conversations WHERE public_id = %s", (public_id,)
    ).fetchone() == ("t_01", "c_01")
    assert "Ningún aviso" in client.get(f"/chat/{public_id}").text


def test_message_shows_progress_then_the_reply(client):
    public_id = start(client)
    sent = client.post(f"/chat/{public_id}/messages", data={"text": "Hola"}, headers=HX)
    assert "Hola" in sent.text and "/progress?after=" in sent.text
    assert 'id="composer" hx-swap-oob="true" disabled' in sent.text  # no second send meanwhile
    done = say(client, public_id, "¿Me oyes?")
    assert STUB_REPLY in done and 'class="cases" hx-swap-oob="true"' in done
    assert 'id="composer" hx-swap-oob="true">' in done  # enabled again
    page = client.get(f"/chat/{public_id}").text
    assert page.count(STUB_REPLY) == 2 and "¿Me oyes?" in page


def test_progress_lists_the_turns_steps_until_the_reply(client, seeded):
    public_id = start(client)
    conv = internal_id(seeded, public_id)
    with seeded.transaction():
        seeded.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES (%s, 'user', 'x')",
            (conv,),
        )
        for seq, (kind, tool) in enumerate([("model_call", None), ("tool_call", "get_clause")], 1):
            seeded.execute(
                "INSERT INTO agent_events (conversation_id, turn, seq, kind, payload)"
                " VALUES (%s, 1, %s, %s, %s)",
                (conv, seq, kind, psycopg.types.json.Jsonb({"tool": tool} if tool else {})),
            )
    polled = client.get(f"/chat/{public_id}/progress", params={"after": 0, "n": 3}).text
    assert "Pensando" in polled and "Leyendo una cláusula" in polled
    assert "n=4" in polled  # keeps polling
    reloaded = client.get(f"/chat/{public_id}").text  # reload mid-turn: still waiting
    assert "/progress?after=" in reloaded and "disabled" in reloaded
    stopped = client.get(f"/chat/{public_id}/progress", params={"after": 0, "n": 500}).text
    assert "Recarga la página" in stopped and "hx-get" not in stopped


def test_tenant_text_is_escaped(client):
    public_id = start(client)
    sent = client.post(
        f"/chat/{public_id}/messages", data={"text": "<script>alert(1)</script>"}, headers=HX
    )
    assert "<script>alert" not in sent.text and "&lt;script&gt;" in sent.text
    page = client.get(f"/chat/{public_id}").text
    assert "<script>alert" not in page


def test_send_refused_while_a_turn_runs(client, seeded):
    public_id = start(client)
    conv = internal_id(seeded, public_id)
    with psycopg.connect(get_settings().agent_database_url, autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(%s)", (conv,))
        busy = client.post(f"/chat/{public_id}/messages", data={"text": "Hola"}, headers=HX)
    assert busy.status_code == 409
    assert (
        seeded.execute(
            "SELECT count(*) FROM messages WHERE conversation_id = %s", (conv,)
        ).fetchone()[0]
        == 0
    )


@pytest.mark.parametrize("text", ["", "   ", "x" * 4001])
def test_message_length_is_checked(client, text):
    public_id = start(client)
    r = client.post(f"/chat/{public_id}/messages", data={"text": text}, headers=HX)
    assert r.status_code == 422


def test_unknown_conversation_or_tenant(client):
    assert client.get(f"/chat/{NOWHERE}").status_code == 404
    assert client.get(f"/trace/{NOWHERE}").status_code == 404
    r = client.post(f"/chat/{NOWHERE}/messages", data={"text": "x"}, headers=HX)
    assert r.status_code == 404
    r = client.post("/chat", data={"tenant_id": "t_01", "contract_id": "c_02"}, headers=HX)
    assert r.status_code == 404


# ---------------------------------------------------------------- forms only from HTMX (D26)


def test_posts_without_the_htmx_header_are_refused(client, seeded):
    public_id = start(client)
    assert client.post("/chat", data={"tenant_id": "t_01"}).status_code == 403
    assert client.post(f"/chat/{public_id}/messages", data={"text": "x"}).status_code == 403
    r = client.post("/operator/approvals/1", data={"decision": "approved"})
    assert r.status_code == 403
    conv = internal_id(seeded, public_id)
    assert (
        seeded.execute(
            "SELECT count(*) FROM messages WHERE conversation_id = %s", (conv,)
        ).fetchone()[0]
        == 0
    )


def test_no_page_can_be_framed(client):
    responses = [client.get(p) for p in ("/chat", "/operator", "/health", "/static/style.css")]
    responses += [
        client.get(f"/chat/{NOWHERE}"),  # 404
        client.post("/operator/approvals/1", data={"decision": "approved"}),  # 403
    ]
    for r in responses:
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["content-security-policy"] == "frame-ancestors 'none'"


@pytest.mark.parametrize("path", ["/api/operator/approvals/1", "/api/conversations"])
def test_json_api_refuses_a_body_without_content_type(client, path):
    # fetch(..., {mode: "no-cors", body: new Blob([...])}) sends no Content-Type, no preflight.
    body = '{"decision": "approved", "tenant_id": "t_01"}'
    r = client.post(path, content=body, headers={"content-type": ""})
    assert r.status_code == 422


def test_progress_ignores_a_negative_poll_count(client):
    public_id = start(client)
    r = client.get(f"/chat/{public_id}/progress", params={"after": 0, "n": -(10**6)})
    assert "n=1" in r.text


def test_json_api_refuses_a_cross_site_form_body(client):
    # A cross-site form can send text/plain without a preflight; the API must not parse it.
    r = client.post(
        "/api/operator/approvals/1",
        content='{"decision": "approved"}',
        headers={"content-type": "text/plain"},
    )
    assert r.status_code == 422


# ---------------------------------------------------------------- full flow, trace, operator


def scripted(*script):
    agent, _ = agent_with(*script)
    app.dependency_overrides[get_agent] = lambda: agent


def test_full_repair_flow_through_the_screens(client, seeded):
    public_id = start(client)
    conv = internal_id(seeded, public_id)

    scripted(
        response(
            tool_use("open_case", category="boiler_fault", description="La caldera no calienta")
        ),
        answer("He abierto el aviso. ¿Sabes por qué ha fallado?"),
    )
    say(client, public_id, "La caldera no calienta.")
    case = seeded.execute("SELECT id FROM cases WHERE conversation_id = %s", (conv,)).fetchone()[0]

    scripted(
        response(
            tool_use("set_fault_cause", case_id=case, cause="age",
                     justification="Caldera de más de quince años"),
        ),
        response(tool_use("request_owner_approval", case_id=case)),
        answer("La paga el propietario; antes debe aprobar el coste.", ["c_01_09", "c_02_02"]),
    )  # fmt: skip
    done = say(client, public_id, "Es muy antigua, tiene quince años.")
    assert "Esperando al propietario" in done
    assert not seeded.execute("SELECT 1 FROM slot_offers WHERE case_id = %s", (case,)).fetchone()

    operator = client.get("/operator").text
    assert "boiler_fault" in operator and "280 EUR" in operator and "Approve" in operator
    approval = seeded.execute("SELECT id FROM approvals WHERE case_id = %s", (case,)).fetchone()[0]
    scripted(  # the owner's answer opens a turn: the agent offers slots (D38, D39)
        response(tool_use("find_slots", case_id=case)),
        answer("El propietario lo ha aprobado. Tengo estas citas: ¿cuál prefieres?"),
    )
    decided = client.post(
        f"/operator/approvals/{approval}", data={"decision": "approved"}, headers=HX
    ).text
    assert f"case {case} is now payer_decided" in decided and "No approval waiting" in decided
    slot = seeded.execute(
        "SELECT slot_id FROM slot_offers WHERE case_id = %s ORDER BY slot_id LIMIT 1", (case,)
    ).fetchone()[0]
    scripted(
        response(tool_use("book_slot", case_id=case, slot_id=slot, tenant_accepts_cost=False)),
        answer("Listo, la visita queda confirmada."),
    )
    say(client, public_id, "Me viene bien la primera.")
    again = client.post(
        f"/operator/approvals/{approval}", data={"decision": "rejected"}, headers=HX
    ).text
    assert "not applied" in again and "is not pending" in again

    assert "Visita confirmada" in client.get(f"/chat/{public_id}").text

    trace = client.get(f"/trace/{public_id}").text
    for expected in (
        "Turn 1", "Turn 4", "Model call 1", "claude-sonnet-5-5", "set_fault_cause",
        "find_slots", "request_owner_approval", "<code>new</code> → <code>reported</code>",
        "<code>pending_owner_approval</code> → <code>payer_decided</code> by "
        "<strong>owner</strong>",
        "Owner decision", "<strong>approved</strong>", "approval_requested",
        "booking_confirmed", "Me viene bien la primera.", "antes debe aprobar el coste",
    ):  # fmt: skip
        assert expected in trace, expected
    # The cited clause of this contract, with its text; another contract's clause is dropped.
    clause = seeded.execute(
        "SELECT number, title, text FROM clauses WHERE id = 'c_01_09'"
    ).fetchone()
    assert f"{clause[0]} · {clause[1]}" in trace and clause[2][:40] in trace
    assert "c_02_02" not in trace


def test_trace_shows_refusals_and_blocks_without_raw_db_errors(client, seeded):
    public_id = start(client)
    conv = internal_id(seeded, public_id)
    with seeded.transaction():
        seeded.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES (%s, 'user', 'x')",
            (conv,),
        )
        for seq, kind, payload in [
            (1, "tool_error", {"tool": "book_slot", "input": {}, "error": "Refused nicely.",
                               "detail": "UniqueViolation: secret internals"}),
            (2, "output_blocked", {"kinds": ["tenant_name"]}),
            (3, "reply", {"cited_clause_ids": [], "fallback": True}),
        ]:  # fmt: skip
            seeded.execute(
                "INSERT INTO agent_events (conversation_id, turn, seq, kind, payload)"
                " VALUES (%s, 1, %s, %s, %s)",
                (conv, seq, kind, psycopg.types.json.Jsonb(payload)),
            )
    trace = client.get(f"/trace/{public_id}").text
    assert "Refused nicely." in trace and "tenant_name" in trace and "safe fallback" in trace
    assert "secret internals" not in trace


def test_operator_shows_escalations_with_a_trace_link(client):
    public_id = start(client)
    say(client, public_id, "Hola")  # the stub escalates everything
    page = client.get("/operator").text
    assert "stub agent escalates everything" in page and f"/trace/{public_id}" in page


def test_operator_decision_must_be_approve_or_reject(client):
    r = client.post("/operator/approvals/1", data={"decision": "maybe"}, headers=HX)
    assert r.status_code == 422


def test_operator_rejects_and_the_tenant_sees_it(client):
    from agent.tools.repairs import request_owner_approval
    from tests.test_repairs import call, decided, session_for

    public_id = start(client)
    s01 = session_for("t_01", "c_01")
    case = decided(s01, "boiler_fault", "age")
    approval = call(request_owner_approval, s01, case_id=case)["approval_id"]
    page = client.post(
        f"/operator/approvals/{approval}", data={"decision": "rejected"}, headers=HX
    ).text
    assert f"case {case} is now closed_rejected" in page
    assert "Rechazado por el propietario" in client.get(f"/chat/{public_id}").text
