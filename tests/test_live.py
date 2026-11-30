"""The live view and the system map (D33)."""

from app.web import system_map
from tests.test_agent import answer, response, tool_use
from tests.test_web import HX, NOWHERE, client, internal_id, say, scripted, start  # noqa: F401


def test_the_live_picker_opens_a_live_view(client):  # noqa: F811
    assert "vista en vivo" in client.get("/live").text
    r = client.post("/chat", data={"tenant_id": "t_10", "live": "1"}, headers=HX)
    target = r.headers["HX-Redirect"]
    assert target.startswith("/live/")
    page = client.get(target).text
    public_id = target.rsplit("/", 1)[1]
    assert f'src="/chat/{public_id}?embed=1"' in page
    for panel in ("records", "flow", "log"):
        assert f'hx-get="/live/{public_id}/{panel}"' in page
    assert (
        client.post("/chat", data={"tenant_id": "t_10"}, headers=HX)
        .headers["HX-Redirect"]
        .startswith("/chat/")
    )


def test_the_embedded_chat_has_no_site_header_and_can_be_framed_here_only(client):  # noqa: F811
    public_id = start(client)
    embedded = client.get(f"/chat/{public_id}", params={"embed": "1"})
    assert 'class="embed"' in embedded.text and "Decision flow" not in embedded.text
    assert "Decision flow" in client.get(f"/chat/{public_id}").text
    assert embedded.headers["content-security-policy"] == "frame-ancestors 'self'"
    assert embedded.headers["x-frame-options"] == "SAMEORIGIN"
    for page in (f"/chat/{public_id}", "/operator", f"/live/{public_id}"):
        r = client.get(page)
        assert r.headers["x-frame-options"] == "DENY", page
        assert r.headers["content-security-policy"] == "frame-ancestors 'none'", page


def test_the_panels_show_the_booking_with_its_address_path_and_log(client, seeded):  # noqa: F811
    public_id = start(client)
    conv = internal_id(seeded, public_id)
    assert "Waiting for the first message" in client.get(f"/live/{public_id}/log").text
    scripted(
        response(tool_use("open_case", category="dripping_tap", description="Gotea el grifo")),
        answer("¿Cómo ha pasado?"),
    )
    say(client, public_id, "Gotea el grifo de la cocina.")
    case = seeded.execute("SELECT id FROM cases WHERE conversation_id = %s", (conv,)).fetchone()[0]
    scripted(
        response(tool_use("set_fault_cause", case_id=case, cause="daily_wear",
                          justification="Zapata gastada")),
        response(tool_use("find_slots", case_id=case)),
        answer("Lo pagas tú: 60 €. Tengo estas citas."),
    )  # fmt: skip
    say(client, public_id, "Es la zapata, está gastada. Acepto el coste.")
    slot = seeded.execute(
        "SELECT slot_id FROM slot_offers WHERE case_id = %s ORDER BY slot_id LIMIT 1", (case,)
    ).fetchone()[0]
    scripted(
        response(tool_use("book_slot", case_id=case, slot_id=slot, tenant_accepts_cost=True)),
        answer("Reservado."),
    )
    say(client, public_id, "La primera.")

    rows = client.get(f"/live/{public_id}/records").text
    address = seeded.execute(
        "SELECT p.address FROM properties p JOIN contracts c ON c.property_id = p.id"
        " WHERE c.id = 'c_01'"
    ).fetchone()[0]
    assert "Bookings" in rows and "confirmed" in rows and address in rows
    assert "booking_confirmed" in rows and "handyman" in rows
    assert "starts_at" in rows and "+00:00" not in rows, "payload times in Madrid time too"
    flow = client.get(f"/live/{public_id}/flow").text
    assert 'class="flow has-path"' in flow and "viewBox" in flow and 'width="' not in flow[:400]
    log = client.get(f"/live/{public_id}/log").text
    assert log.index("Reservado") < log.index("Gotea el grifo"), "newest first"
    assert "book_slot" in log and "LLM" in log
    assert client.get(f"/live/{public_id}/secrets").status_code == 404
    assert client.get(f"/live/{NOWHERE}").status_code == 404


def test_how_it_works_explains_every_stage(client):  # noqa: F811
    page = client.get("/how").text
    for s in system_map.STAGES:
        assert f'href="#stage-{s.id}"' in page and f'id="stage-{s.id}"' in page
    assert page.count("LLM call") >= 4  # legend + the three LLM stages
    kinds = {s.kind for s in system_map.STAGES}
    assert kinds == set(system_map.KINDS)
    ends = {b for _, b, _ in system_map.EDGES} | {a for a, _, _ in system_map.EDGES}
    assert ends <= set(system_map.BY_ID)


def test_payload_times_are_shown_in_madrid_time():
    from db.records import _plain

    shown = _plain({"slot_id": 2, "starts_at": "2026-12-02T15:00:00+00:00", "note": "2026"})
    assert shown == {"slot_id": 2, "starts_at": "2026-12-02 16:00", "note": "2026"}


def test_log_times_are_madrid_time():
    import datetime as dt

    from app.web.routes import templates

    utc = dt.datetime(2026, 11, 30, 18, 46, 53, tzinfo=dt.UTC)
    assert templates.env.filters["madrid"](utc) == "19:46:53"
