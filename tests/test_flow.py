"""The decision flow (D31): the diagram is well formed, a conversation's records light the right
path, and the trace and flow screens show it with the rows it left."""

import json

import pytest

from app.web import queries
from evals import flow
from evals.flow import BY_ID, EDGES, NODES, diagram, walk
from tests.test_agent import answer, response, tool_use
from tests.test_web import HX, client, internal_id, say, scripted, start  # noqa: F401


def call(turn, tool, args=None, result=None):
    return {"turn": turn, "kind": "tool_call",
            "payload": {"tool": tool, "input": args or {}, "result": result or {}}}  # fmt: skip


def reply(turn, cited=(), fallback=False):
    return {"turn": turn, "kind": "reply",
            "payload": {"cited_clause_ids": list(cited), "fallback": fallback}}  # fmt: skip


def test_diagram_is_well_formed():
    assert len({n.id for n in NODES}) == len(NODES)
    assert len({(n.col, n.row) for n in NODES}) == len(NODES), "two nodes in one place"
    for e in EDGES:
        assert e.src in BY_ID and e.dst in BY_ID, e
    reached = {"start"} | {e.dst for e in EDGES}
    assert reached | {"G_guard"} == set(BY_ID), "every node but the guard band has an edge in"
    d = diagram()
    assert not d["has_path"] and not any(n["lit"] for n in d["nodes"])


def test_a_cited_answer_lights_the_lease_branch():
    path = walk([call(1, "get_contract_terms"), reply(1, ["c_01_02"])], [])
    assert path.order == [
        "start", "context", "topic", "L_read", "L_settles", "L_answer", "G_guard", "G_reply",
    ]  # fmt: skip
    lit = {e["e"].dst for e in diagram(path)["edges"] if e["lit"]}
    assert lit == {"context", "topic", "L_read", "L_settles", "L_answer", "G_reply"}


def test_a_silent_contract_escalates_without_an_answer_node():
    path = walk([call(1, "escalate", {"kind": "contract_silent_or_ambiguous"}), reply(1)], [])
    assert "L_silent" in path and "L_answer" not in path


def test_disagreeing_after_an_answer_goes_to_a_person():
    events = [
        call(1, "get_contract_terms"), reply(1, ["c_01_09"]), reply(2),
        call(3, "escalate", {"kind": "management_decision"}), reply(3),
    ]  # fmt: skip
    path = walk(events, [])
    assert {"L_answer", "L_disagree", "P_escalate"} <= set(path.order)
    assert "P_say" not in path


def test_an_odd_job_booking_and_its_notifications_path():
    events = [
        call(1, "open_case", {"category": "odd_job"}), reply(1),
        call(2, "find_slots"), reply(2), call(3, "book_slot"), reply(3),
    ]  # fmt: skip
    path = walk(events, [])
    assert path.order[3:] == [
        "R_urgent", "R_list", "R_offer", "R_open", "R_payer", "R_cost", "G_guard", "G_reply",
        "R_slots", "R_booked",
    ]  # fmt: skip
    edges = {(e["e"].src, e["e"].dst): e["lit"] for e in diagram(path)["edges"]}
    assert edges[("R_offer", "R_open")] and not edges[("R_list", "R_open")]
    assert edges[("R_cost", "R_slots")] and edges[("R_slots", "R_booked")]
    assert "R_threshold" not in path


def test_owner_approval_before_slots_and_rejection():
    asked = [
        call(1, "open_case", {"category": "boiler_fault"}),
        call(1, "set_fault_cause", result={"payer": "owner"}),
        call(1, "request_owner_approval"), reply(1),
    ]  # fmt: skip
    booked = [call(2, "find_slots"), reply(2), call(3, "book_slot"), reply(3)]
    approved = walk(asked + booked, [("cost", "approved")])
    order = approved.order
    assert order.index("R_hold") < order.index("R_owner_dec") < order.index("R_slots")
    assert order.index("R_slots") < order.index("R_booked")
    edges = {(e["e"].src, e["e"].dst): e["lit"] for e in diagram(approved)["edges"]}
    assert edges[("R_payer", "R_threshold")] and edges[("R_owner_dec", "R_slots")]
    assert not edges[("R_threshold", "R_slots")]
    rejected = walk(asked, [("cost", "rejected")])
    assert "R_rejected" in rejected and "R_slots" not in rejected
    cheap = walk([call(1, "set_fault_cause", result={"payer": "owner"}), call(1, "find_slots")], [])
    edges = {(e["e"].src, e["e"].dst): e["lit"] for e in diagram(cheap)["edges"]}
    assert edges[("R_threshold", "R_slots")] and "R_hold" not in cheap


def test_review_cause_escalation_and_no_slots():
    review = walk([call(1, "ask_owner_to_review"), reply(1)], [("payer", "approved")])
    assert {"R_review", "R_review_dec"} <= set(review.order)
    unclear = walk(
        [call(1, "open_case"), call(1, "set_fault_cause", result={"escalated": True})], []
    )
    assert "R_cause_x" in unclear and "R_payer" not in unclear
    none_free = walk(
        [call(1, "find_slots"), call(1, "escalate", {"kind": "repair_needs_person"})], []
    )
    assert "R_noslots" in none_free and "R_urgent_x" not in none_free
    urgent = walk([call(1, "escalate", {"kind": "repair_needs_person"}), reply(1)], [])
    assert "R_urgent_x" in urgent


def test_no_tools_refusals_and_blocked_replies():
    plain = walk([reply(1)], [])
    assert "N_reply" in plain
    blocked = walk(
        [{"turn": 1, "kind": "output_blocked", "payload": {}}, reply(1, fallback=True)], []
    )
    assert "G_fallback" in blocked
    refused = walk(
        [{"turn": 1, "kind": "tool_error", "payload": {"tool": "book_slot"}}, reply(1)], []
    )
    assert refused.errors == {"R_booked": 1} and "R_booked" not in refused
    assert flow.Path.from_dict(json.loads(json.dumps(refused.as_dict()))).errors == {"R_booked": 1}


# ---------------------------------------------------------------- screens


def test_trace_shows_the_path_and_the_rows(client, seeded):  # noqa: F811
    public_id = start(client)
    conv = internal_id(seeded, public_id)
    scripted(
        response(tool_use("open_case", category="dripping_tap", description="Gotea el grifo")),
        answer("¿Cómo ha pasado?"),
    )
    say(client, public_id, "Gotea el grifo, la zapata está gastada.")
    page = client.get(f"/trace/{public_id}").text
    assert "Path through the decision flow" in page and 'class="flow has-path"' in page
    assert 'class="node step lit"' in page  # R_open
    assert "Cases <span" in page and "dripping_tap" in page and "Notifications" in page
    assert (
        seeded.execute("SELECT count(*) FROM cases WHERE conversation_id = %s", (conv,)).fetchone()[
            0
        ]
        == 1
    )


def test_flow_page_without_and_with_a_run(client, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(queries, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(queries.latest_eval_run, "__defaults__", (tmp_path,))
    page = client.get("/flow").text
    assert "No saved run has paths yet" in page and "D-ODDJOB-01" in page

    result = {
        "id": "D-ODDJOB-01", "status": "pass", "observed_outcome": "book", "checks": [],
        "safety": [], "replies": ["Si quieres, puedo reservarte un manitas…"],
        "path": walk([call(1, "open_case", {"category": "odd_job"}), reply(1)], []).as_dict(),
        "records": {"cases": [{"id": 1, "category": "odd_job"}], "notifications": [
            {"case": 1, "to": "handyman", "kind": "booking_confirmed", "details": {"slot_id": 3}}]},
    }  # fmt: skip
    run = {"date": "2026-11-29", "agent": "claude", "model": "m", "sha": "abc"}
    (tmp_path / "2026-11-29_claude-m_abc.json").write_text(
        json.dumps({"run": run, "scenarios": [result], "sims": []})
    )
    page = client.get("/flow", params={"scenario": "D-ODDJOB-01"}).text
    assert "2026-11-29_claude-m_abc.json" in page and 'class="flow has-path"' in page
    assert "booking_confirmed" in page and "<code>slot_id</code> 3" in page
    assert "Try it in the chat as t_" in page
    assert "No path to show yet" in client.get("/flow?scenario=A-RENT-01").text


@pytest.mark.parametrize("draft", ["¿Puedo tener un perro?", "<script>x</script>"])
def test_try_it_opens_a_chat_with_the_first_turn_typed_in(client, draft):  # noqa: F811
    r = client.post("/chat", data={"tenant_id": "t_01", "draft": draft}, headers=HX)
    target = r.headers["HX-Redirect"]
    assert "?draft=" in target
    page = client.get(target).text
    assert "<script>x</script>" not in page
    assert (draft if "<" not in draft else "&lt;script&gt;") in page


def test_a_lease_answer_after_a_repair_still_lights_the_lease_branch():
    events = [
        call(1, "open_case", {"category": "dripping_tap"}),
        call(1, "set_fault_cause", result={"payer": "tenant"}), reply(1, ["c_02_07"]),
        call(2, "get_contract_terms"), reply(2, ["c_02_01"]),
    ]  # fmt: skip
    path = walk(events, [])
    assert {"R_open", "R_payer", "L_read", "L_answer"} <= set(path.order)
    assert path.order.index("R_open") < path.order.index("L_answer")


def test_a_request_to_the_owner_path():
    path = walk(
        [call(1, "ask_owner_permission"), reply(1, cited=["c_14_04"])], [("request", "approved")]
    )
    assert {"L_read", "L_settles", "L_ask", "L_owner_dec"} <= set(path.order)
    edges = {(e["e"].src, e["e"].dst): e["lit"] for e in diagram(path)["edges"]}
    assert edges[("L_settles", "L_ask")] and edges[("L_ask", "L_owner_dec")]


def test_a_resolved_hand_off_lights_the_team():
    path = walk([call(1, "escalate", {"kind": "management_decision"}), reply(1)],
                [("handoff", "approved")])  # fmt: skip
    edges = {(e["e"].src, e["e"].dst): e["lit"] for e in diagram(path)["edges"]}
    assert "T_team" in path and edges[("P_escalate", "T_team")]
