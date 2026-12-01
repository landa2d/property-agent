"""Add a tenant from a lease PDF uploaded on the screens (D37).

The same extraction as `python -m extraction` (D32: quotes checked by code, rejected fields fall
back to ambiguous or not_stated), then the records the agent needs: an owner, a property and
the tenants, made from the lease's parties and address, and the contract with its clauses and
terms. Everything is written in one transaction as the admin role, and saved as JSON next to
the PDF in the uploads directory (gitignored) so the app's reseed loads it again.

What the lease does not say comes from the person uploading it: the owner's approval threshold
(from the management agreement, D2) and the zone, which decides which handymen can go. Contact
details are left empty: the demo sends no email or message.
"""

from __future__ import annotations

import datetime as dt
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import anthropic
import psycopg
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.config import get_settings
from db import people
from db.seed import insert_contract, insert_people
from domain.models import Owner, Parties, Property, PropertyTerm, Tenant, UploadedContract
from extraction.extract import Extractor, Meta, Result
from extraction.pdf_text import read_pdf

MAX_BYTES = 5_000_000
MAX_PAGES = 30
MAX_CHARS = 150_000  # about 40k tokens; the 16 seed leases are 3.5k-5k characters
MIN_CHARS = 500
CALL_TIMEOUT_S = 180
UPLOAD_LOCK = 2  # advisory lock key space (1 is the open-cases trigger, D20)
UNASSIGNED = "unassigned"  # no handyman covers it: repairs go to a person
# The seed zones and the Madrid postcodes that fall mostly in each (approximate on purpose:
# the form lets the person pick the zone when the postcode is not here).
ZONES = {
    "chamberi": ("28003", "28010", "28015"),
    "salamanca": ("28001", "28006", "28028"),
    "retiro": ("28007", "28009"),
    "arganzuela": ("28005", "28045"),
    "tetuan": ("28020", "28029", "28039"),
    "carabanchel": ("28019", "28025", "28044"),
}
_POSTCODE = re.compile(r"\b(28\d{3})\b")
_UPLOADED_ID = re.compile(r"^c_u(\d+)$")
_lock = threading.Lock()  # one upload at a time: ids, and at most one Opus call running


class OnboardError(RuntimeError):
    """The PDF cannot become a tenant; the message is shown to the person who uploaded it."""


@dataclass
class Outcome:
    uploaded: UploadedContract
    fallback: dict[str, str] = field(default_factory=dict)  # field -> why it was not trusted


def busy() -> bool:
    return _lock.locked()


def check_pdf(data: bytes) -> None:
    """Refuse what is not a small, readable PDF before any model call is paid for."""
    if not data.startswith(b"%PDF-"):
        raise OnboardError("The file is not a PDF.")
    if len(data) > MAX_BYTES:
        raise OnboardError(f"The PDF is larger than {MAX_BYTES // 1_000_000} MB.")


def zone_for(address: str) -> str:
    match = _POSTCODE.search(address)
    code = match.group(1) if match else ""
    return next((zone for zone, codes in ZONES.items() if code in codes), UNASSIGNED)


def next_number(conn: psycopg.Connection, directory: Path) -> int:
    """After every uploaded contract in the database and in the uploads directory."""
    ids = [r[0] for r in conn.execute("SELECT id FROM contracts WHERE id LIKE 'c\\_u%'")]
    ids += [p.stem for p in directory.glob("c_u*.*")]
    numbers = [int(m.group(1)) for i in ids if (m := _UPLOADED_ID.match(i))]
    return max(numbers, default=0) + 1


TENANT_PLACEHOLDER, OWNER_PLACEHOLDER = "Tenant of {cid}", "Owner of {cid}"
ADDRESS_PLACEHOLDER = "Address not read ({cid})"
LABELS = {"parties": "parties", "property": "address"}


def _person(
    conn: psycopg.Connection, name: str, role: str, new: Owner | Tenant, notes: list, links: list
):
    """The record for one party named in the lease: a new person; the existing one with
    exactly that name (the same owner of two flats, or a tenant who signs a second lease);
    or, when the name would confuse the reply guard, a placeholder to fill in later."""
    verdict, detail = people.name_check(conn, name, role)
    if verdict == "ok":
        return new.model_copy(update={"name": name})
    if verdict == "same":
        table = people.TABLES[role]
        cols = "id, name, email, phone" + (", proxy_name" if role == "owner" else "")
        row = conn.execute(f"SELECT {cols} FROM {table} WHERE id = %s", (detail,)).fetchone()
        links.append(f"{name} was already in the database as {role} {detail}: linked to it.")
        model = Owner if role == "owner" else Tenant
        return model(**dict(zip(cols.split(", "), row, strict=True)))
    why = detail if verdict == "short" else f"is too close to {detail}, already in the database"
    notes.append(
        f"The lease names {name!r} as {role}, which {why}: the reply guard could not tell them "
        f"apart, so a placeholder was used. Fill in the full name."
    )
    return new


def build(
    conn: psycopg.Connection, result: Result, n: int, *, threshold_eur: int, zone: str, pdf: str
) -> UploadedContract:
    """The records made from an extraction. Nothing here refuses: what could not be read or
    used gets a placeholder and a note, and the side panel asks for it (D37)."""
    key, cid = f"u{n:02d}", f"c_u{n:02d}"
    notes = [f"Clause left out, it could not be found in the PDF text: {k.removeprefix('clause ')}"
             f" ({v})." for k, v in result.dropped.items()]  # fmt: skip
    notes += [f"{f} was not trusted after the retry and is stored as not settled ({v})."
              for f, v in result.fallback.items()]  # fmt: skip
    terms = {}
    for name in ("parties", "property"):
        term = result.contract.term(name)
        terms[name] = term.value if term.status == "stated" else None
        if terms[name] is None:
            notes.append(f"The lease's {LABELS[name]} could not be read ({term.status}): a "
                         "placeholder was used, fill it in.")  # fmt: skip
    parties = Parties.model_validate(terms["parties"]) if terms["parties"] else None

    placeholder = Owner(id=f"o_{key}", name=OWNER_PLACEHOLDER.format(cid=cid), email="", phone="")
    links: list[str] = []
    owner = (
        _person(conn, parties.owner, "owner", placeholder, notes, links) if parties else placeholder
    )
    if owner.id == placeholder.id and parties and parties.owner_representative:
        proxy = parties.owner_representative
        verdict, detail = people.name_check(conn, proxy, "proxy")
        if verdict == "ok":
            owner = owner.model_copy(update={"proxy_name": proxy})
        else:
            why = detail if verdict == "short" else f"is too close to {detail}"
            notes.append(f"The owner's representative {proxy!r} {why}: left out.")
    tenants: list[Tenant] = []
    for i, name in enumerate(parties.tenants if parties else [None], start=1):
        new = Tenant(id=f"t_{key}_{i}", name=TENANT_PLACEHOLDER.format(cid=cid), email="",
                     phone="")  # fmt: skip
        person = _person(conn, name, "tenant", new, notes, links) if name else new
        if person.id not in {t.id for t in tenants}:
            tenants.append(person)

    address = PropertyTerm.model_validate(terms["property"]).address if terms["property"] else None
    prop = Property(
        id=f"p_{key}", address=address or ADDRESS_PLACEHOLDER.format(cid=cid),
        zone=zone if zone != "auto" else zone_for(address or ""), owner_id=owner.id,
        approval_threshold_eur=threshold_eur,
    )  # fmt: skip
    contract = result.contract.model_copy(
        update={"owner_id": owner.id, "tenant_ids": [t.id for t in tenants]}
    )
    return UploadedContract(
        owner=owner, property=prop, tenants=tenants, contract=contract, pdf=pdf,
        cost_usd=result.cost_usd, uploaded_at=dt.datetime.now(dt.UTC), notes=notes, linked=links,
    )  # fmt: skip


def new_people(u: UploadedContract) -> tuple[list[Owner], list[Tenant]]:
    """The people this upload created; linked ones already exist."""
    key = u.contract.id.removeprefix("c_")
    owners = [u.owner] if u.owner.id == f"o_{key}" else []
    return owners, [t for t in u.tenants if t.id.startswith(f"t_{key}_")]


def record(contract_id: str) -> UploadedContract | None:
    path = get_settings().uploads_dir / f"{contract_id}.json"
    if not _UPLOADED_ID.match(contract_id) or not path.exists():
        return None
    try:
        return UploadedContract.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def clear_notes(contract_id: str) -> bool:
    """The person checked the notes of an upload: they no longer keep the warning icon on."""
    path = get_settings().uploads_dir / f"{contract_id}.json"
    u = record(contract_id)
    if u is None or not u.notes:
        return False
    _write_atomically(path, u.model_copy(update={"notes": []}).model_dump_json(indent=2))
    return True


def all_notes() -> dict[str, list[str]]:
    """The notes of every upload, by contract id, for the missing-data icons and panel."""
    found = {}
    for path in sorted(get_settings().uploads_dir.glob("c_u*.json")):
        try:
            u = UploadedContract.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        found[u.contract.id] = u.notes
    return found


def _write_atomically(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def onboard(
    data: bytes, *, threshold_eur: int, zone: str, extractor: Extractor | None = None
) -> Outcome:
    """PDF bytes -> a tenant who can chat about that lease. Raises OnboardError."""
    check_pdf(data)
    if zone != "auto" and zone not in ZONES and zone != UNASSIGNED:
        raise OnboardError(f"Unknown zone {zone!r}.")
    settings = get_settings()
    directory = settings.uploads_dir
    directory.mkdir(parents=True, exist_ok=True)
    if not _lock.acquire(blocking=False):
        raise OnboardError("Another lease is being read. Try again in a minute.")
    written: list[Path] = []
    try:
        with psycopg.connect(settings.database_url, autocommit=True) as conn:
            # Also across processes (more than one worker): ids and files stay one per upload.
            if not conn.execute("SELECT pg_try_advisory_lock(%s, 0)", (UPLOAD_LOCK,)).fetchone()[0]:
                raise OnboardError("Another lease is being read. Try again in a minute.")
            n = next_number(conn, directory)
            cid = f"c_u{n:02d}"
            pdf = directory / f"{cid}.pdf"
            pdf.write_bytes(data)
            written.append(pdf)
            try:
                pages = len(PdfReader(pdf).pages)
                text = read_pdf(pdf).text if pages <= MAX_PAGES else ""
            except (PdfReadError, ValueError, OSError) as e:
                raise OnboardError("The PDF could not be read.") from e
            if pages > MAX_PAGES:
                raise OnboardError(f"The PDF has {pages} pages; the limit is {MAX_PAGES}.")
            if len(text) > MAX_CHARS:  # bounds the paid call, whatever the PDF compresses (M2)
                raise OnboardError(
                    f"The PDF holds {len(text)} characters; the limit is {MAX_CHARS}."
                )
            if len(text) < MIN_CHARS:
                raise OnboardError("The PDF has almost no text (a scan?): it cannot be read.")
            meta = Meta(id=cid, property_id=f"p_u{n:02d}", owner_id=f"o_u{n:02d}", tenant_ids=[])
            extractor = extractor or Extractor(client=_client())
            result = extractor.extract(pdf, meta, partial=True)
            record = directory / f"{cid}.json"
            with conn.transaction(), conn.cursor() as cur:
                uploaded = build(
                    conn, result, n, threshold_eur=threshold_eur, zone=zone, pdf=pdf.name
                )
                owners, tenants = new_people(uploaded)
                insert_people(cur, owners, tenants, [uploaded.property])
                insert_contract(cur, uploaded.contract, "uploaded", f"data/uploads/{pdf.name}")
                # Written before the commit: if it fails, the rows roll back too (L3).
                written.append(record)
                _write_atomically(record, uploaded.model_dump_json(indent=2))
        written.clear()  # committed: keep the files
        return Outcome(uploaded=uploaded, fallback=dict(result.fallback))
    finally:
        for path in written:
            path.unlink(missing_ok=True)
        _lock.release()


def _client() -> anthropic.Anthropic:
    """A hung call must not hold the upload lock for the SDK's default 10 minutes."""
    return anthropic.Anthropic(timeout=CALL_TIMEOUT_S, max_retries=1)


def update_contacts(role: str, record_id: str, values: dict[str, str]) -> None:
    """Keep the saved records of uploaded leases in step with what the side panel fills in
    (contacts, names, the address), so the app's reseed does not lose it. Every record that
    holds that person is updated: a person linked from a later upload lives in both."""
    for path in sorted(get_settings().uploads_dir.glob("c_u*.json")):
        u = UploadedContract.model_validate_json(path.read_text(encoding="utf-8"))
        if role == "property" and u.property.id == record_id:
            u = u.model_copy(update={"property": u.property.model_copy(update=values)})
        elif role == "owner" and u.owner.id == record_id:
            u = u.model_copy(update={"owner": u.owner.model_copy(update=values)})
        elif role == "tenant" and record_id in u.contract.tenant_ids:
            tenants = [t.model_copy(update=values) if t.id == record_id else t for t in u.tenants]
            u = u.model_copy(update={"tenants": tenants})
        else:
            continue
        _write_atomically(path, u.model_dump_json(indent=2))


# ---------------------------------------------------------------- deleting an upload


@dataclass
class Deletion:
    """What deleting an uploaded lease removes, shown before it is confirmed."""

    contract_id: str
    address: str
    people: list[str]  # names of the people this upload created
    conversations: int
    blockers: list[str]  # why it cannot be deleted (a later upload uses its people)


def _created_ids(u: UploadedContract | None, cid: str, conn: psycopg.Connection) -> list[str]:
    key = cid.removeprefix("c_")
    if u is not None:
        owners, tenants = new_people(u)
        return [p.id for p in (*owners, *tenants)]
    rows = conn.execute(  # no record left: what the ids say it created
        "SELECT owner_id FROM contracts WHERE id = %s AND owner_id = %s UNION ALL"
        " SELECT tenant_id FROM contract_tenants WHERE contract_id = %s AND tenant_id LIKE %s",
        (cid, f"o_{key}", cid, f"t\\_{key}\\_%"),
    ).fetchall()
    return [r[0] for r in rows]


def deletion(conn: psycopg.Connection, contract_id: str) -> Deletion:
    row = conn.execute(
        "SELECT c.source, p.address FROM contracts c JOIN properties p ON p.id = c.property_id"
        " WHERE c.id = %s",
        (contract_id,),
    ).fetchone()
    if row is None or row[0] != "uploaded" or not _UPLOADED_ID.match(contract_id):
        raise OnboardError("Only an uploaded lease can be deleted here.")
    created = _created_ids(record(contract_id), contract_id, conn)
    names = conn.execute(
        "SELECT name FROM (SELECT id, name FROM owners UNION ALL SELECT id, name FROM tenants) p"
        " WHERE id = ANY(%s) ORDER BY id",
        (created,),
    ).fetchall()
    used = conn.execute(  # people of this upload that another lease relies on
        "SELECT DISTINCT contract_id FROM ("
        " SELECT contract_id FROM contract_tenants WHERE tenant_id = ANY(%(p)s)"
        " UNION ALL SELECT id FROM contracts WHERE owner_id = ANY(%(p)s)"
        " UNION ALL SELECT c.id FROM properties pr JOIN contracts c ON c.property_id = pr.id"
        "  WHERE pr.owner_id = ANY(%(p)s)) x WHERE contract_id <> %(c)s ORDER BY 1",
        {"p": created, "c": contract_id},
    ).fetchall()
    conversations = conn.execute(
        "SELECT count(*) FROM conversations WHERE contract_id = %s", (contract_id,)
    ).fetchone()[0]
    return Deletion(
        contract_id=contract_id, address=row[1], people=[n for (n,) in names],
        conversations=conversations,
        blockers=[f"{c} links a person this upload created: delete {c} first." for (c,) in used],
    )  # fmt: skip


def delete_upload(contract_id: str) -> Deletion:
    """Remove an uploaded lease and everything that hangs from it (D37): its chats and their
    log, cases, bookings (the slots go free again), the property, the people it created (not
    the ones it linked), and the PDF and record. Raises OnboardError when it cannot."""
    settings = get_settings()
    directory = settings.uploads_dir
    if not _lock.acquire(blocking=False):
        raise OnboardError("A lease is being read. Try again in a minute.")
    try:
        with psycopg.connect(settings.database_url) as conn, conn.transaction():
            if not conn.execute(
                "SELECT pg_try_advisory_xact_lock(%s, 0)", (UPLOAD_LOCK,)
            ).fetchone()[0]:
                raise OnboardError("A lease is being read. Try again in a minute.")
            gone = deletion(conn, contract_id)
            if gone.blockers:
                raise OnboardError(" ".join(gone.blockers))
            created = _created_ids(record(contract_id), contract_id, conn)
            # The append-only logs of these chats go with them: an erasure, like the seed
            # loader's reset, and only for this contract (D37).
            conn.execute("SELECT set_config('app.reset_logs', 'on', true)")
            conn.execute(
                "UPDATE slots SET status = 'free' WHERE id IN (SELECT b.slot_id FROM bookings b"
                " JOIN cases k ON k.id = b.case_id WHERE k.contract_id = %s)",
                (contract_id,),
            )
            property_id = conn.execute(
                "DELETE FROM contracts WHERE id = %s RETURNING property_id", (contract_id,)
            ).fetchone()[0]
            conn.execute("DELETE FROM properties WHERE id = %s", (property_id,))
            conn.execute("DELETE FROM tenants WHERE id = ANY(%s)", (created,))
            conn.execute("DELETE FROM owners WHERE id = ANY(%s)", (created,))
            # Inside the transaction: if a file cannot be removed, nothing is deleted.
            for suffix in (".json", ".pdf"):
                (directory / f"{contract_id}{suffix}").unlink(missing_ok=True)
        return gone
    finally:
        _lock.release()
