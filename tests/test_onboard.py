"""Add a tenant from a lease PDF (D37): extraction -> owner, property, tenants and contract,
then a chat on that lease; and the database screen. The model is replaced by a fake that
returns a seed contract, so no credentials are needed."""

import itertools

import psycopg
import pytest

from agent.stub import StubAgent
from app.api.conversations import get_agent
from app.main import app
from app.web import routes
from data.seeds import CONTRACTS_OUT, load_reference
from db.seed import load_contracts, load_uploaded, seed
from db.session import connect_agent, tenant_transaction
from domain.models import ContractTerm, ResolvedContract
from extraction import onboard
from extraction.extract import ExtractionError, Result
from tests.test_web import HX, client  # noqa: F401

PDF = (CONTRACTS_OUT / "c_01.pdf").read_bytes()


NAMES = itertools.cycle([f"Ramona Quintero {s}" for s in ("Albar", "Bedoya", "Cuesta", "Dávila",
              "Esteban", "Fajardo", "Galindo", "Herrán")])  # fmt: skip


class FakeExtractor:
    """What Opus would return for c_01's PDF, under the ids the upload gave it, with party
    names no one in the database has (the guard tells people apart by name)."""

    def __init__(
        self, unreadable: str = "", tenant: str = "", owner: str = "", fallback: bool = False
    ):
        self.unreadable = unreadable  # a field the fake reports as not_stated
        self.fallback = {"pets": "test"} if fallback else {}  # a field not trusted
        self.tenant = tenant or next(NAMES)
        self.owner = owner or f"Owner {self.tenant}"

    def extract(self, pdf, meta, partial=False) -> Result:
        assert partial  # uploads keep what they can find (D37)
        assert pdf.read_bytes() == PDF and not meta.tenant_ids
        text = (CONTRACTS_OUT / "c_01.json").read_text(encoding="utf-8")
        contract = ResolvedContract.model_validate_json(text.replace('"c_01', f'"{meta.id}'))
        parties = {"owner": self.owner, "owner_representative": None, "tenants": [self.tenant]}
        terms = [
            ContractTerm(field=t.field, value=None, status="not_stated", clause_id=None,
                         quote=None) if t.field == self.unreadable
            else t.model_copy(update={"value": parties}) if t.field == "parties" else t
            for t in contract.terms
        ]  # fmt: skip
        contract = contract.model_copy(
            update={"property_id": meta.property_id, "owner_id": meta.owner_id, "terms": terms}
        )
        return Result(contract=contract, rejected={}, fallback=self.fallback, calls=[])


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path))
    return tmp_path


def test_a_lease_pdf_becomes_a_tenant_who_can_chat_about_it(seeded, uploads):
    fake = FakeExtractor(fallback=True)
    outcome = onboard.onboard(PDF, threshold_eur=250, zone="auto", extractor=fake)
    u = outcome.uploaded
    assert u.contract.id == "c_u01" and u.owner.id == "o_u01" and u.property.id == "p_u01"
    assert [t.name for t in u.tenants] == [fake.tenant]
    assert u.property.zone == "chamberi"  # 28010, from the address in the lease
    assert u.property.approval_threshold_eur == 250 and outcome.fallback == {"pets": "test"}
    assert u.notes == ["pets was not trusted after the retry and is stored as not settled (test)."]
    assert (uploads / "c_u01.pdf").read_bytes() == PDF and (uploads / "c_u01.json").exists()

    source, n_terms = seeded.execute(
        "SELECT c.source, count(t.*) FROM contracts c JOIN contract_terms t ON t.contract_id = c.id"
        " WHERE c.id = 'c_u01' GROUP BY c.source"
    ).fetchone()
    assert (source, n_terms) == ("uploaded", 14)
    # The agent reads it like any other lease: as agent_app, under RLS, for that tenant only.
    with connect_agent() as conn, tenant_transaction(conn, "t_u01_1", "c_u01"):
        rent = conn.execute("SELECT value FROM contract_terms WHERE field = 'rent_eur'").fetchone()
        others = conn.execute("SELECT count(*) FROM contracts WHERE id <> 'c_u01'").fetchone()[0]
    assert rent[0] > 0 and others == 0

    second = onboard.onboard(PDF, threshold_eur=0, zone="tetuan", extractor=FakeExtractor())
    assert second.uploaded.contract.id == "c_u02" and second.uploaded.property.zone == "tetuan"


def test_a_reseed_of_the_app_keeps_uploaded_leases(seeded, uploads):
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor())
    seed(seeded, load_reference(), load_contracts(), reset=True, uploaded=load_uploaded())
    assert seeded.execute("SELECT source FROM contracts WHERE id = 'c_u01'").fetchone() == (
        "uploaded",
    )
    seed(seeded, load_reference(), load_contracts(), reset=True)  # tests and evals: seeds only
    assert seeded.execute("SELECT count(*) FROM contracts WHERE id = 'c_u01'").fetchone() == (0,)


def test_a_lease_whose_parties_cannot_be_read_gets_placeholders(seeded, uploads):
    u = onboard.onboard(
        PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor(unreadable="parties")
    ).uploaded
    assert [t.name for t in u.tenants] == ["Tenant of c_u01"] and u.owner.name == "Owner of c_u01"
    assert any("parties could not be read" in n for n in u.notes)
    assert seeded.execute("SELECT name FROM tenants WHERE id = 't_u01_1'").fetchone() == (
        "Tenant of c_u01",
    )
    assert not onboard.busy()


def test_an_unreadable_address_gets_a_placeholder_and_no_handyman(seeded, uploads):
    u = onboard.onboard(
        PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor(unreadable="property")
    ).uploaded
    assert u.property.address == "Address not read (c_u01)" and u.property.zone == "unassigned"


@pytest.mark.parametrize(
    ("data", "reason"),
    [(b"hello", "not a PDF"), (b"%PDF-" + b"0" * onboard.MAX_BYTES, "larger than")],
)
def test_what_is_not_a_small_pdf_is_refused_before_any_model_call(data, reason):
    with pytest.raises(onboard.OnboardError, match=reason):
        onboard.check_pdf(data)


def test_the_zone_comes_from_the_postcode_or_goes_to_a_person():
    assert onboard.zone_for("Calle Falsa 1, 28045 Madrid") == "arganzuela"
    assert onboard.zone_for("Calle Falsa 1, 08001 Barcelona") == onboard.UNASSIGNED


# ---------------------------------------------------------------- screens


@pytest.fixture
def can_extract(monkeypatch, uploads):
    monkeypatch.setattr(routes, "credentials_available", lambda: True)
    monkeypatch.setattr(onboard, "Extractor", lambda **_: FakeExtractor(fallback=True))
    routes.UPLOADS.clear()


def post_pdf(client, data=PDF, headers=HX, **params):  # noqa: F811
    return client.post("/tenants/upload", params=params, content=data, headers=headers)


def test_upload_then_chat_as_the_new_tenant(client, can_extract):  # noqa: F811
    assert "Add tenant" in client.get("/live").text and "Add tenant" in client.get("/chat").text
    card = post_pdf(client, live="true", threshold=300)
    assert card.status_code == 200 and "Reading the lease" in card.text
    job = card.text.split("/tenants/upload/", 1)[1].split('"', 1)[0]
    # TestClient ran the background extraction before returning: the next poll has the result.
    done = client.get(f"/tenants/upload/{job}").text
    assert "Lease added <code>c_u01</code>" in done and "Ramona Quintero" in done
    assert "300 €" in done and "things to complete" in done and "pets was not trusted" in done
    assert '"tenant_id": "t_u01_1"' in done and '"live": "1"' in done
    r = client.post("/chat", data={"tenant_id": "t_u01_1", "contract_id": "c_u01", "live": "1"},
                    headers=HX)  # fmt: skip
    assert r.headers["HX-Redirect"].startswith("/live/")
    assert "subido" in client.get("/chat").text  # listed first, marked as uploaded


def test_uploads_are_refused_with_a_reason(client, can_extract, monkeypatch):  # noqa: F811
    assert post_pdf(client, headers={}).status_code == 403  # not from this app's pages
    assert "not a PDF" in post_pdf(client, data=b"<html>").text
    assert "Unknown zone" in post_pdf(client, zone="mars").text
    assert "threshold" in post_pdf(client, threshold=-1).text
    monkeypatch.setattr(routes, "credentials_available", lambda: False)
    assert "No Claude credentials" in post_pdf(client).text
    lost = client.get("/tenants/upload/nope")  # e.g. the server restarted mid-upload
    assert lost.status_code == 200 and "server restarted" in lost.text


def test_the_database_screen_lists_everyone(client, seeded, can_extract):  # noqa: F811
    onboard.onboard(PDF, threshold_eur=200, zone="unassigned", extractor=FakeExtractor())
    page = client.get("/database")
    assert page.status_code == 200
    text = page.text
    for section in ("Tenants", "Owners", "Handymen", "Properties", "Contracts"):
        assert f"<h2>{section}" in text
    assert "Lucía Ferrer Domínguez" in text and "Ramona Quintero" in text and 'id="c_u01"' in text
    assert "no handyman" in text  # the uploaded property has no zone
    handymen = seeded.execute("SELECT name, phone FROM handymen").fetchall()
    assert all(name in text and phone not in text for name, phone in handymen)
    assert "rent_eur" in text and "not stated" in text


def test_the_stub_agent_answers_on_an_uploaded_lease(client, can_extract):  # noqa: F811
    app.dependency_overrides[get_agent] = StubAgent
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor())
    r = client.post("/chat", data={"tenant_id": "t_u01_1", "contract_id": "c_u01"}, headers=HX)
    public_id = r.headers["HX-Redirect"].rsplit("/", 1)[1]
    assert client.get(f"/chat/{public_id}").status_code == 200


# ---------------------------------------------------------------- review of D37


def guard(tenant: str, contract: str, reply: str) -> list[str]:
    with connect_agent() as conn, tenant_transaction(conn, tenant, contract):
        return conn.execute("SELECT other_party_mentions(%s)", (reply,)).fetchone()[0]


def test_an_upload_without_contact_details_does_not_block_other_tenants(seeded, uploads):
    fake = FakeExtractor()
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=fake)  # email and phone ''
    assert guard("t_01", "c_01", "Tu fianza es de 900 €.") == []  # H1: '' matched every reply
    assert guard("t_01", "c_01", f"Habla con {fake.tenant}.") == ["tenant_name"]
    assert guard("t_u01_1", "c_u01", f"Hola, {fake.tenant}.") == []


def test_a_party_already_in_the_database_is_linked_not_duplicated(seeded, uploads):
    u = onboard.onboard(
        PDF, threshold_eur=200, zone="auto",
        extractor=FakeExtractor(tenant="Lucía Ferrer Domínguez", owner="Marta Vidal Ortega"),
    ).uploaded  # fmt: skip
    assert [t.id for t in u.tenants] == ["t_01"] and u.owner.id == "o_01"
    assert len(u.linked) == 2 and not u.notes
    assert seeded.execute("SELECT count(*) FROM tenants WHERE id LIKE 't\\_u%'").fetchone() == (0,)
    contracts = seeded.execute(
        "SELECT contract_id FROM contract_tenants WHERE tenant_id = 't_01' ORDER BY 1"
    ).fetchall()
    assert contracts == [("c_01",), ("c_u01",)]  # her second lease, one person
    # The guard still lets each of her chats name her and her owner.
    assert guard("t_01", "c_u01", "Hola, Lucía Ferrer Domínguez. Marta Vidal Ortega.") == []
    assert guard("t_01", "c_01", "Hola, Lucía Ferrer Domínguez.") == []
    seed(seeded, load_reference(), load_contracts(), reset=True, uploaded=load_uploaded())
    assert seeded.execute("SELECT owner_id FROM contracts WHERE id = 'c_u01'").fetchone() == (
        "o_01",
    )


@pytest.mark.parametrize(
    ("tenant", "why"),
    [
        ("Lucía Ferrer", "too close to Lucía Ferrer Domínguez"),  # inside a seed tenant's name
        ("Ana", "too short"),
        ("de la", "too short"),
    ],
)
def test_a_name_that_would_confuse_the_guard_becomes_a_placeholder(seeded, uploads, tenant, why):
    u = onboard.onboard(
        PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor(tenant=tenant)
    ).uploaded
    assert u.tenants[0].name == "Tenant of c_u01"
    assert any(tenant in n and why in n for n in u.notes)


def test_too_much_text_is_refused_before_the_paid_call(seeded, uploads, monkeypatch):
    monkeypatch.setattr(onboard, "MAX_CHARS", 1000)

    class Unreachable:
        def extract(self, pdf, meta, partial=False):
            raise AssertionError("the model must not be called")

    with pytest.raises(onboard.OnboardError, match="characters"):
        onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=Unreachable())
    assert list(uploads.iterdir()) == []


def test_a_failed_save_leaves_no_rows_and_no_files(seeded, uploads, monkeypatch):
    def broken(path, text):
        path.write_text("half", encoding="utf-8")
        raise OSError("disk full")

    monkeypatch.setattr(onboard, "_write_atomically", broken)
    with pytest.raises(OSError):
        onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor())
    assert list(uploads.iterdir()) == []
    assert seeded.execute("SELECT count(*) FROM owners WHERE id = 'o_u01'").fetchone() == (0,)


def test_a_bad_uploads_file_is_skipped_not_fatal(seeded, uploads):
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor())
    (uploads / "c_u02.json").write_text("{half", encoding="utf-8")
    claims_a_seed = (uploads / "c_u01.json").read_text(encoding="utf-8").replace('"c_u01', '"c_01')
    (uploads / "c_u03.json").write_text(claims_a_seed, encoding="utf-8")
    assert [u.contract.id for u in load_uploaded()] == ["c_u01"]


# ---------------------------------------------------------------- missing-data icon and panel


def test_an_uploaded_lease_is_flagged_with_what_it_lacks(client, can_extract):  # noqa: F811
    fake = FakeExtractor()
    onboard.onboard(PDF, threshold_eur=200, zone="unassigned", extractor=fake)
    for page in ("/chat", "/live", "/database"):
        text = client.get(page).text
        assert text.count('hx-get="/contracts/c_u01/missing"') >= 1, page
        assert "/contracts/c_01/missing" not in text, page  # seeds have every contact detail
        assert f"No email or phone for {fake.tenant} (tenant)" in text
        assert f"No email or phone for {fake.owner} (owner)" in text
        assert "No handyman covers the address" in text
        assert text.count('id="side-panel"') == 1 and "<title>" in text.split('id="side-panel"')[0]
        assert "side-panel" not in text.split("</title>")[0]  # the panel is in the body, once

    panel = client.get("/contracts/c_u01/missing").text
    assert "Contact details" in panel and fake.tenant in panel and 'name="email"' in panel
    assert "Handyman zone" in panel
    assert "extra_guarantee_eur" in panel and "not stated" in panel  # c_01's unsettled term


def test_the_panel_of_a_complete_lease_lists_only_its_unsettled_terms(client):  # noqa: F811
    panel = client.get("/contracts/c_01/missing").text
    assert "Contact details" not in panel and "Terms the lease does not settle" in panel
    assert client.get("/contracts/c_99/missing").status_code == 404


def test_the_upload_card_carries_the_icon(client, can_extract):  # noqa: F811
    job = post_pdf(client).text.split("/tenants/upload/", 1)[1].split('"', 1)[0]
    done = client.get(f"/tenants/upload/{job}").text
    assert 'hx-get="/contracts/c_u01/missing"' in done and "no email, phone" in done


# ---------------------------------------------------------------- filling missing contacts


def fill(client, person, role="tenant", contract="c_u01", **values):  # noqa: F811
    r = client.post(f"/contracts/{contract}/people/{role}/{person}", data=values, headers=HX)
    saved = r.headers.get("HX-Trigger") == "contacts-saved"
    assert saved == ("Saved the" in r.text)  # the page reloads its icons only after a save
    return r.text


def test_missing_contacts_are_filled_from_the_panel(client, can_extract, uploads):  # noqa: F811
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor(fallback=True))
    panel = client.get("/contracts/c_u01/missing").text
    assert 'hx-post="/contracts/c_u01/people/tenant/t_u01_1"' in panel
    assert 'hx-post="/contracts/c_u01/people/owner/o_u01"' in panel

    done = fill(client, "t_u01_1", email="ramona@example.org", phone="+34 611 222 333")
    assert "Saved the email and phone." in done and "t_u01_1" not in done  # no form left for her
    done = fill(client, "o_u01", role="owner", email="owner.u01@example.org")
    assert "Saved the email." in done and 'name="phone"' in done  # the owner still lacks one
    done = fill(client, "o_u01", role="owner", phone="611 999 888")
    assert "Everyone on this contract has an email and a phone" in done
    assert "/contracts/c_u01/missing" in client.get("/chat").text  # the pets note is left
    reviewed = client.post("/contracts/c_u01/notes/reviewed", headers=HX)
    assert "Marked as reviewed" in reviewed.text and reviewed.headers["HX-Trigger"]
    assert "/contracts/c_u01/missing" not in client.get("/chat").text  # no icon any more

    record = load_uploaded()[0]  # a reseed keeps them
    assert record.tenants[0].email == "ramona@example.org" and record.owner.phone == "611 999 888"
    with connect_agent() as conn, tenant_transaction(conn, "t_01", "c_01"):  # the guard knows
        hits = conn.execute(
            "SELECT other_party_mentions('Escribe a ramona@example.org o al 611 222 333')"
        ).fetchone()[0]
    assert hits == ["tenant_email", "tenant_phone"]


@pytest.mark.parametrize(
    ("person", "role", "values", "reason"),
    [
        ("t_u01_1", "tenant", {"email": "not-an-email"}, "is not an email"),
        ("t_u01_1", "tenant", {"phone": "12 34"}, "is not a phone number"),
        ("t_u01_1", "tenant", {}, "Nothing to save"),
        ("t_u01_1", "tenant", {"email": "lucia.ferrer@example.com"}, "Someone else already has"),
        ("t_u01_1", "tenant", {"phone": "+34 600 000 101"}, "Someone else already has"),
        ("t_01", "tenant", {"email": "x@example.org"}, "not part of this contract"),
        ("o_u01", "tenant", {"email": "x@example.org"}, "not part of this contract"),
        ("t_u01_1", "admin", {"email": "x@example.org"}, "not part of this contract"),
    ],
)
def test_bad_contact_details_are_refused(client, can_extract, person, role, values, reason):  # noqa: F811
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor())
    assert reason in fill(client, person, role=role, **values)
    assert client.get("/database").text.count("missing</span>") == 4  # nothing was saved


def test_a_field_already_set_is_not_changed_here(client):  # noqa: F811
    text = fill(client, "t_01", contract="c_01", email="new@example.org")
    assert "already set" in text
    assert (
        client.post("/contracts/c_01/people/tenant/t_01", data={"email": "a@b.org"}).status_code
        == 403
    )  # not from this app's pages


# ---------------------------------------------------------------- create anyway, then fill in


def test_placeholders_are_filled_in_from_the_panel(client, can_extract, uploads):  # noqa: F811
    onboard.onboard(
        PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor(unreadable="parties")
    )
    onboard.onboard(
        PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor(unreadable="property")
    )
    panel = client.get("/contracts/c_u01/missing").text
    assert "Things to check from the upload" in panel and 'name="name"' in panel
    assert "Tenant of c_u01" in client.get("/chat").text  # chat works with the placeholder

    refused = fill(client, "t_u01_1", name="Lucía Ferrer")  # inside a seed tenant's name
    assert "too close to" in refused
    assert "Saved the name" in fill(client, "t_u01_1", name="Celia Montoro Vázquez")
    assert "already set" in fill(client, "t_u01_1", name="Otra Persona Distinta")
    assert load_uploaded()[0].tenants[0].name == "Celia Montoro Vázquez"

    panel = client.get("/contracts/c_u02/missing").text
    assert 'hx-post="/contracts/c_u02/people/property/p_u02"' in panel
    saved = fill(client, "p_u02", role="property", contract="c_u02",
                 address="Calle Nueva 3, 28045 Madrid")  # fmt: skip
    assert "Handymen of arganzuela can now go" in saved
    assert load_uploaded()[1].property.zone == "arganzuela"
    assert "already set" in fill(client, "p_u02", role="property", contract="c_u02", address="X 1")
    # A property only takes an address; a person never does.
    assert "only takes an address" in fill(client, "p_u02", role="property", contract="c_u02",
                                           email="a@b.org")  # fmt: skip


def test_every_failure_has_a_reason(client, can_extract, monkeypatch):  # noqa: F811
    import anthropic
    import httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    cases = {
        ExtractionError("clause SEGUNDA: heading not found"): "None of the lease's clauses",
        ExtractionError("model stopped with max_tokens"): "too long",
        anthropic.APITimeoutError(request): "did not answer",
        anthropic.APIConnectionError(request=request): "could not be reached",
        RuntimeError("boom"): "Unexpected error (RuntimeError: boom)",
    }
    for error, reason in cases.items():
        assert reason in routes.upload_error(error)

        class Failing:
            def extract(self, pdf, meta, partial=False, error=error):
                raise error

        monkeypatch.setattr(onboard, "Extractor", lambda **_: Failing())
        job = post_pdf(client).text.split("/tenants/upload/", 1)[1].split('"', 1)[0]
        card = client.get(f"/tenants/upload/{job}").text
        assert "Not added." in card and reason.replace("'", "&#39;") in card


# ---------------------------------------------------------------- deleting an upload


def test_a_wrong_upload_is_deleted_with_everything_it_made(client, seeded, can_extract, uploads):  # noqa: F811
    from agent.tools.repairs import book_slot
    from tests.test_repairs import CHOICE, call, offered, session_for

    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor())
    s = session_for("t_u01_1", "c_u01")  # a chat on it, with a booked repair and a log
    case, slots = offered(s)
    call(book_slot, s, case_id=case, slot_id=slots[0], **CHOICE)
    seeded.execute(
        "INSERT INTO agent_events (conversation_id, turn, seq, kind, payload)"
        " VALUES (%s, 1, 1, 'reply', '{}')",
        (s.conversation_id,),
    )
    assert "Delete this upload" in client.get("/chat").text  # the bin on its card
    preview = client.get("/contracts/c_u01/delete").text
    assert "1 chat" in preview and "Ramona Quintero" in preview and "Yes, delete c_u01" in preview

    r = client.post("/contracts/c_u01/delete", data={"confirm": "c_u01"}, headers=HX)
    assert "Deleted <code>c_u01</code>" in r.text and r.headers["HX-Trigger"]
    left = seeded.execute(
        "SELECT (SELECT count(*) FROM contracts WHERE id = 'c_u01'),"
        " (SELECT count(*) FROM tenants WHERE id LIKE 't\\_u01%%'),"
        " (SELECT count(*) FROM owners WHERE id = 'o_u01'),"
        " (SELECT count(*) FROM properties WHERE id = 'p_u01'),"
        " (SELECT count(*) FROM conversations WHERE id = %s),"
        " (SELECT count(*) FROM agent_events WHERE conversation_id = %s),"
        " (SELECT status FROM slots WHERE id = %s)",
        (s.conversation_id, s.conversation_id, slots[0]),
    ).fetchone()
    assert left == (0, 0, 0, 0, 0, 0, "free")  # the slot can be booked again
    assert list(uploads.iterdir()) == []
    assert "/contracts/c_u01/delete" not in client.get("/chat").text
    # The log stays append-only for everything else.
    other = session_for("t_01", "c_01")
    seeded.execute(
        "INSERT INTO agent_events (conversation_id, turn, seq, kind, payload)"
        " VALUES (%s, 1, 1, 'reply', '{}')",
        (other.conversation_id,),
    )
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        seeded.execute("DELETE FROM agent_events")
    # The next upload takes the number again.
    again = onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor())
    assert again.uploaded.contract.id == "c_u01"


def test_linked_people_stay_and_a_lease_relied_on_is_not_deleted(client, seeded, can_extract):  # noqa: F811
    first = FakeExtractor()
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=first)
    # A second lease of the same tenant, owned by a seed owner: both people linked.
    second = FakeExtractor(tenant=first.tenant, owner="Marta Vidal Ortega")
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=second)
    blocked = client.post("/contracts/c_u01/delete", data={"confirm": "c_u01"}, headers=HX).text
    assert "c_u02 links a person this upload created: delete c_u02 first." in blocked
    assert "Deleted" in client.post("/contracts/c_u02/delete", data={"confirm": "c_u02"},
                                    headers=HX).text  # fmt: skip
    assert seeded.execute("SELECT count(*) FROM owners WHERE id = 'o_01'").fetchone() == (1,)
    assert "Deleted" in client.post("/contracts/c_u01/delete", data={"confirm": "c_u01"},
                                    headers=HX).text  # fmt: skip


def test_only_uploads_can_be_deleted_and_only_when_confirmed(client, can_extract):  # noqa: F811
    assert "Only an uploaded lease" in client.get("/contracts/c_01/delete").text
    assert (
        "Only an uploaded lease"
        in client.post("/contracts/c_01/delete", data={"confirm": "c_01"}, headers=HX).text
    )
    onboard.onboard(PDF, threshold_eur=200, zone="auto", extractor=FakeExtractor())
    assert client.post("/contracts/c_u01/delete", data={}, headers=HX).status_code == 422
    assert client.post("/contracts/c_u01/delete", data={"confirm": "c_u01"}).status_code == 403


# ---------------------------------------------------------------- the lease card


def test_a_lease_with_two_tenants_asks_who_is_writing(client, can_extract, monkeypatch):  # noqa: F811
    two = FakeExtractor(tenant="DIEGO LANDA DE LA PEÑA")

    def extract(pdf, meta, partial=False):
        result = FakeExtractor.extract(two, pdf, meta, partial)
        both = [two.tenant, "Rosa Ibarra Gómez"]
        terms = [
            t.model_copy(update={"value": {**t.value, "tenants": both}})
            if t.field == "parties" else t
            for t in result.contract.terms
        ]  # fmt: skip
        result.contract = result.contract.model_copy(update={"terms": terms})
        return result

    monkeypatch.setattr(two, "extract", extract)
    monkeypatch.setattr(onboard, "Extractor", lambda **_: two)
    job = post_pdf(client, live="true").text.split("/tenants/upload/", 1)[1].split('"', 1)[0]
    card = client.get(f"/tenants/upload/{job}").text
    assert "Who is writing?" in card and "This lease has 2 tenants" in card
    assert card.count('class="tenant-choice"') == 2
    assert "Diego Landa de la Peña" in card  # capitals shown in normal case
    assert "1 Sep 2025 → 31 Aug 2026" in card  # readable dates, not ISO


def test_the_zone_can_be_picked_when_the_address_has_no_postcode(client, can_extract):  # noqa: F811
    onboard.onboard(PDF, threshold_eur=200, zone="unassigned", extractor=FakeExtractor())
    panel = client.get("/contracts/c_u01/missing").text
    assert 'name="zone"' in panel and 'hx-post="/contracts/c_u01/people/property/p_u01"' in panel
    assert "Unknown zone" in fill(client, "p_u01", role="property", zone="mars")
    assert "Saved the zone" in fill(client, "p_u01", role="property", zone="chamberi")
    assert "already set" in fill(client, "p_u01", role="property", zone="retiro")
    assert load_uploaded()[0].property.zone == "chamberi"


def test_static_files_change_url_when_they_change(client):  # noqa: F811
    page = client.get("/chat").text
    assert "/static/style.css?v=" in page and "/static/panel.js?v=" in page
    assert 'href="/static/style.css"' not in page
