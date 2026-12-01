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


def _stated(result: Result, name: str):
    term = result.contract.term(name)
    if term.status != "stated":
        raise OnboardError(
            f"The lease's {name} could not be read with certainty ({term.status}), so no "
            "tenant was created. Nothing was saved."
        )
    return term.value


def build(result: Result, n: int, *, threshold_eur: int, zone: str, pdf: str) -> UploadedContract:
    parties = Parties.model_validate(_stated(result, "parties"))
    address = PropertyTerm.model_validate(_stated(result, "property")).address
    key = f"u{n:02d}"
    owner = Owner(
        id=f"o_{key}", name=parties.owner, email="", phone="",
        proxy_name=parties.owner_representative,
    )  # fmt: skip
    tenants = [
        Tenant(id=f"t_{key}_{i}", name=name, email="", phone="")
        for i, name in enumerate(parties.tenants, start=1)
    ]
    prop = Property(
        id=f"p_{key}", address=address, zone=zone if zone != "auto" else zone_for(address),
        owner_id=owner.id, approval_threshold_eur=threshold_eur,
    )  # fmt: skip
    contract = result.contract.model_copy(update={"tenant_ids": [t.id for t in tenants]})
    return UploadedContract(
        owner=owner, property=prop, tenants=tenants, contract=contract, pdf=pdf,
        cost_usd=result.cost_usd, uploaded_at=dt.datetime.now(dt.UTC),
    )  # fmt: skip


def check_names(conn: psycopg.Connection, uploaded: UploadedContract) -> None:
    """The output guard blocks a reply that names someone outside the session's contract
    (D6), matching whole words. A party name that is a common word ("de"), or that is or
    contains a person already in the database, would block other tenants' replies, so it is
    refused (D37 review, M1)."""
    names = [uploaded.owner.name, *(t.name for t in uploaded.tenants)]
    if uploaded.owner.proxy_name:
        names.append(uploaded.owner.proxy_name)
    for name in names:
        words = [w for w in re.split(r"\W+", name) if w]
        if len(words) < 2 or sum(len(w) for w in words) < 5:
            raise OnboardError(f"The party name {name!r} is too short to be a person's full name.")
        clash = conn.execute(
            "SELECT p.name FROM (SELECT name FROM tenants UNION SELECT name FROM owners"
            " UNION SELECT proxy_name FROM owners WHERE proxy_name IS NOT NULL) p"
            " WHERE position(guard_words(p.name) IN guard_words(%s)) > 0"
            " OR position(guard_words(%s) IN guard_words(p.name)) > 0 LIMIT 1",
            (name, name),
        ).fetchone()
        if clash:
            raise OnboardError(
                f"{name!r} is already in the database as {clash[0]!r}. The reply guard tells "
                "people apart by name, so upload a lease whose parties have other names."
            )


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
            result = (extractor or Extractor(client=_client())).extract(pdf, meta)
            uploaded = build(result, n, threshold_eur=threshold_eur, zone=zone, pdf=pdf.name)
            check_names(conn, uploaded)
            record = directory / f"{cid}.json"
            with conn.transaction(), conn.cursor() as cur:
                insert_people(cur, [uploaded.owner], uploaded.tenants, [uploaded.property])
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


def update_contacts(contract_id: str, role: str, person_id: str, values: dict[str, str]) -> None:
    """Keep the saved record of an uploaded lease in step with contact details added later,
    so the app's reseed does not lose them. A seed contract has no record: nothing to do."""
    path = get_settings().uploads_dir / f"{contract_id}.json"
    if not _UPLOADED_ID.match(contract_id) or not path.exists():
        return
    uploaded = UploadedContract.model_validate_json(path.read_text(encoding="utf-8"))
    if role == "owner" and uploaded.owner.id == person_id:
        uploaded = uploaded.model_copy(update={"owner": uploaded.owner.model_copy(update=values)})
    else:
        tenants = [
            t.model_copy(update=values) if t.id == person_id else t for t in uploaded.tenants
        ]
        uploaded = uploaded.model_copy(update={"tenants": tenants})
    _write_atomically(path, uploaded.model_dump_json(indent=2))
