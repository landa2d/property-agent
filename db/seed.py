"""Load seeds into Postgres: reference data from data/seeds, contracts from data/contracts/*.json.

Reference tables are emptied and reloaded in one transaction. That cascades to all operational
data and the append-only logs, so it refuses once conversations exist unless `reset=True`
(`python -m db.seed --reset`, development only). Contracts are read from the committed JSON
(resolved by `make data`), so loading needs no PDF rendering.
"""

import datetime as dt
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from app.config import get_settings
from data.seeds import CONTRACTS_OUT, EXTRACTED_OUT, Reference, load_reference
from domain.models import ResolvedContract

MADRID = ZoneInfo("Europe/Madrid")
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
        cur.executemany(
            "INSERT INTO owners (id, name, email, phone, proxy_name) VALUES (%s, %s, %s, %s, %s)",
            [(o.id, o.name, o.email, o.phone, o.proxy_name) for o in ref.owners.values()],
        )
        cur.executemany(
            "INSERT INTO tenants (id, name, email, phone) VALUES (%s, %s, %s, %s)",
            [(t.id, t.name, t.email, t.phone) for t in ref.tenants.values()],
        )
        cur.executemany(
            "INSERT INTO properties (id, address, zone, owner_id, approval_threshold_eur)"
            " VALUES (%s, %s, %s, %s, %s)",
            [
                (p.id, p.address, p.zone, p.owner_id, p.approval_threshold_eur)
                for p in ref.properties.values()
            ],
        )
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
            cur.execute(
                "INSERT INTO contracts (id, property_id, owner_id, source, pdf_path)"
                " VALUES (%s, %s, %s, %s, %s)",
                (c.id, c.property_id, c.owner_id, source, f"data/contracts/{c.id}.pdf"),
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


def main() -> None:
    reset = "--reset" in sys.argv[1:]
    contracts = load_contracts()
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        try:
            seed(conn, load_reference(), contracts, reset=reset)
        except LiveDataError as e:  # app start must not fail, nor erase data
            print(f"seed skipped: {e}")
            return
    print(f"seeded {len(contracts)} contracts ({get_settings().contract_source})")


if __name__ == "__main__":
    main()
