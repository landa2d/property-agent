"""Load seeds into Postgres: reference data from data/seeds, contracts from data/contracts/*.json.

Reference tables are emptied and reloaded in one transaction. That cascades to all operational
data and the append-only logs, so it refuses once conversations exist unless `reset=True`
(`python -m db.seed --reset`, development only). Contracts are read from the committed JSON
(resolved by `make data`), so loading needs no PDF rendering.
"""

import datetime as dt
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from app.config import get_settings
from data.seeds import CONTRACTS_OUT, EXTRACTED_OUT, Reference, load_reference
from domain.models import ResolvedContract, UploadedContract

MADRID = ZoneInfo("Europe/Madrid")
UPLOADS_LABEL = "data/uploads"
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TABLES = (
    "contract_terms",
    "clauses",
    "contract_tenants",
    "contracts",
    "slots",
    "handymen",
    "repair_catalog",
    "properties",
    "tenants",
    "owners",
)


def load_contracts(directory: Path | None = None) -> list[ResolvedContract]:
    """The resolved contracts: from the seeds, or from extraction when CONTRACT_SOURCE is
    `extracted` (D32), so the same agent evals run on either."""
    if directory is None:
        directory = (
            EXTRACTED_OUT if get_settings().contract_source == "extracted" else CONTRACTS_OUT
        )
    contracts = [
        ResolvedContract.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted(directory.glob("c_*.json"))
    ]
    if not contracts:
        raise FileNotFoundError(f"no contracts in {directory}: run `make extract` first")
    return contracts


def first_monday_after(day: dt.date) -> dt.date:
    return day + dt.timedelta(days=7 - day.weekday())


def materialise_slots(ref: Reference) -> list[tuple[str, dt.datetime, dt.datetime, str]]:
    """Weekly slots from the Monday after `today` (D17), so slots are never in the past."""
    anchor = first_monday_after(get_settings().today)
    rows = []
    for week in range(ref.calendar.weeks):
        monday = anchor + dt.timedelta(weeks=week)
        for h in ref.handymen.values():
            for s in h.weekly_slots:
                day = monday + dt.timedelta(days=WEEKDAYS.index(s.weekday))
                start = dt.datetime.combine(day, s.start, MADRID)
                end = dt.datetime.combine(day, s.end, MADRID)
                rows.append((h.id, start, end, "booked" if s.booked else "free"))
    return rows


class LiveDataError(RuntimeError):
    pass


def seed(
    conn: psycopg.Connection,
    ref: Reference,
    contracts: list[ResolvedContract],
    *,
    reset: bool = False,
    source: str | None = None,
    uploaded: list[UploadedContract] | tuple = (),
) -> None:
    """Reload reference data. Truncating cascades to every operational table and the
    append-only logs, so it refuses when conversations exist unless `reset=True` (dev only)."""
    source = source or get_settings().contract_source
    if source not in ("seed", "extracted"):
        raise ValueError(f"CONTRACT_SOURCE must be seed or extracted, not {source!r}")
    with conn.transaction(), conn.cursor() as cur:
        live = cur.execute("SELECT count(*) FROM conversations").fetchone()[0]
        if live and not reset:
            raise LiveDataError(
                f"{live} conversation(s) exist; seeding would erase them and the audit log. "
                "Use `python -m db.seed --reset` to wipe a development database."
            )
        cur.execute("SELECT set_config('app.reset_logs', 'on', true)")
        cur.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
        insert_people(cur, ref.owners.values(), ref.tenants.values(), ref.properties.values())
        cur.executemany(
            "INSERT INTO handymen (id, name, phone, skills, zones) VALUES (%s, %s, %s, %s, %s)",
            [
                (h.id, h.name, h.phone, [str(s) for s in h.skills], h.zones)
                for h in ref.handymen.values()
            ],
        )
        cur.executemany(
            "INSERT INTO slots (handyman_id, starts_at, ends_at, status) VALUES (%s, %s, %s, %s)",
            materialise_slots(ref),
        )
        cur.executemany(
            "INSERT INTO repair_catalog (category, description, required_skill,"
            " typical_cost_eur, paid_by_tenant, owner_arranges) VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (
                    r.category,
                    r.description,
                    str(r.required_skill),
                    r.typical_cost_eur,
                    r.paid_by_tenant,
                    r.owner_arranges,
                )
                for r in ref.repair_catalog.values()
            ],
        )
        for c in contracts:
            insert_contract(cur, c, source, f"data/contracts/{c.id}.pdf")
        for u in uploaded:
            key = u.contract.id.removeprefix("c_")
            owners = [u.owner] if u.owner.id == f"o_{key}" else []
            tenants = [t for t in u.tenants if t.id.startswith(f"t_{key}_")]
            linked = [u.owner.id] if not owners else []
            linked += [t.id for t in u.tenants if t not in tenants]
            # People linked to an existing record (D37) must still exist: seeds or an earlier
            # upload. If not, this lease is skipped rather than failing the whole load.
            found = cur.execute(
                "SELECT count(*) FROM (SELECT id FROM owners UNION ALL SELECT id FROM tenants) p"
                " WHERE id = ANY(%s)",
                (linked,),
            ).fetchone()[0]
            if found != len(linked):
                print(f"skipped {u.contract.id}: a linked person no longer exists", file=sys.stderr)
                continue
            insert_people(cur, owners, tenants, [u.property])
            insert_contract(cur, u.contract, "uploaded", f"{UPLOADS_LABEL}/{u.pdf}")


def insert_people(cur, owners, tenants, properties) -> None:
    cur.executemany(
        "INSERT INTO owners (id, name, email, phone, proxy_name) VALUES (%s, %s, %s, %s, %s)",
        [(o.id, o.name, o.email, o.phone, o.proxy_name) for o in owners],
    )
    cur.executemany(
        "INSERT INTO tenants (id, name, email, phone) VALUES (%s, %s, %s, %s)",
        [(t.id, t.name, t.email, t.phone) for t in tenants],
    )
    cur.executemany(
        "INSERT INTO properties (id, address, zone, owner_id, approval_threshold_eur)"
        " VALUES (%s, %s, %s, %s, %s)",
        [(p.id, p.address, p.zone, p.owner_id, p.approval_threshold_eur) for p in properties],
    )


def insert_contract(cur, c: ResolvedContract, source: str, pdf_path: str) -> None:
    cur.execute(
        "INSERT INTO contracts (id, property_id, owner_id, source, pdf_path)"
        " VALUES (%s, %s, %s, %s, %s)",
        (c.id, c.property_id, c.owner_id, source, pdf_path),
    )
    cur.executemany(
        "INSERT INTO contract_tenants (contract_id, tenant_id) VALUES (%s, %s)",
        [(c.id, t) for t in c.tenant_ids],
    )
    cur.executemany(
        "INSERT INTO clauses (id, contract_id, position, number, title, text, page, "
        "supersedes_clause_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        [
            (k.id, c.id, i, k.number, k.title, k.text, k.page, k.supersedes_clause_id)
            for i, k in enumerate(c.clauses)
        ],
    )
    cur.executemany(
        "INSERT INTO contract_terms (contract_id, field, value, status, clause_id, quote)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        [
            (
                c.id,
                t.field,
                None if t.value is None else Jsonb(t.value),
                str(t.status),
                t.clause_id,
                t.quote,
            )
            for t in c.terms
        ],
    )


def load_uploaded(directory: Path | None = None) -> list[UploadedContract]:
    """Leases added from the screens (D37), so the app's own reseed keeps them. Tests and evals
    never pass these to `seed`: their databases hold the seeds only. A file that no longer
    loads, or that claims an id outside the upload range, is skipped so the app still starts."""
    directory = directory or get_settings().uploads_dir
    found = []
    for path in sorted(directory.glob("c_u*.json")):
        try:
            u = UploadedContract.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"skipped {path.name}: {e}", file=sys.stderr)
            continue
        key = path.stem.removeprefix("c_")
        # Its own ids are in the upload range; owner and tenants may be linked people (D37).
        ok = (
            re.fullmatch(r"u\d+", key)
            and [u.contract.id, u.property.id] == [f"c_{key}", f"p_{key}"]
            and u.contract.owner_id == u.owner.id == u.property.owner_id
            and u.contract.tenant_ids == [t.id for t in u.tenants]
        )
        if not ok:
            print(f"skipped {path.name}: ids outside the upload range", file=sys.stderr)
            continue
        found.append(u)
    return found


def main() -> None:
    reset = "--reset" in sys.argv[1:]
    contracts, uploaded = load_contracts(), load_uploaded()
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        try:
            seed(conn, load_reference(), contracts, reset=reset, uploaded=uploaded)
        except LiveDataError as e:  # app start must not fail, nor erase data
            print(f"seed skipped: {e}")
            return
    print(
        f"seeded {len(contracts)} contracts ({get_settings().contract_source})"
        f" and {len(uploaded)} uploaded"
    )


if __name__ == "__main__":
    main()
