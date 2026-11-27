"""Migrations and the seed loader against a real Postgres."""

import psycopg
import pytest

from data.seeds import load_reference
from db.migrate import migrate
from db.seed import load_contracts, seed


@pytest.fixture
def seeded(conn):
    migrate(conn)
    seed(conn, load_reference(), load_contracts())
    return conn


def test_seed_loads_everything_and_is_idempotent(seeded):
    seed(seeded, load_reference(), load_contracts())  # second load: same result
    counts = seeded.execute(
        "SELECT (SELECT count(*) FROM contracts), (SELECT count(*) FROM contract_terms), "
        "(SELECT count(*) FROM contract_tenants), (SELECT count(*) FROM handymen)"
    ).fetchone()
    assert counts == (16, 16 * 14, 17, 7)


def test_slots_materialised_with_fully_booked_handyman(seeded):
    rows = dict(
        seeded.execute(
            "SELECT handyman_id, bool_and(status = 'booked') FROM slots GROUP BY handyman_id"
        ).fetchall()
    )
    assert rows["h_04"] is True
    assert rows["h_01"] is False


def test_db_rejects_non_verbatim_quote(seeded):
    with pytest.raises(psycopg.errors.RaiseException, match="verbatim"), seeded.transaction():
        seeded.execute(
            "UPDATE contract_terms SET quote = 'The rent is cheap' "
            "WHERE contract_id = 'c_01' AND field = 'rent_eur'"
        )


def test_db_rejects_quote_from_another_contracts_clause(seeded):
    with pytest.raises(psycopg.errors.RaiseException), seeded.transaction():
        seeded.execute(
            "UPDATE contract_terms SET clause_id = 'c_02_02' "
            "WHERE contract_id = 'c_01' AND field = 'rent_eur'"
        )


def test_annex_supersedes_original_clause(seeded):
    row = seeded.execute(
        "SELECT t.value, c.number, c.supersedes_clause_id FROM contract_terms t "
        "JOIN clauses c ON c.id = t.clause_id WHERE t.contract_id = 'c_08' AND t.field = 'rent_eur'"
    ).fetchone()
    assert row == (1500, "Annex 1", "c_08_02")
