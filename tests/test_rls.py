"""Row Level Security: a tenant sees and writes only their own data, even with raw SQL (D6, D13).

Phase 2 demo: these queries run as `agent_app`, the role the agent uses, with no tool or prompt
in between.
"""

import psycopg
import pytest

from app.config import get_settings
from data.seeds import load_reference
from db.migrate import migrate
from db.seed import load_contracts, seed
from db.session import connect_agent, tenant_transaction

# tenant -> contract; t_03 and t_04 are co-tenants on c_03.
WORLD = {"t_01": "c_01", "t_02": "c_02", "t_03": "c_03", "t_04": "c_03"}


@pytest.fixture
def world(conn):
    """Seed, then give every tenant in WORLD a conversation with one of everything."""
    migrate(conn)
    seed(conn, load_reference(), load_contracts())
    with conn.transaction():
        slot_ids = iter(r[0] for r in conn.execute("SELECT id FROM slots ORDER BY id"))
        for tenant, contract in WORLD.items():
            conv = conn.execute(
                "INSERT INTO conversations (tenant_id, contract_id) VALUES (%s, %s) RETURNING id",
                (tenant, contract),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO messages (conversation_id, role, content) VALUES (%s, 'user', %s)",
                (conv, f"private message from {tenant}"),
            )
            case = conn.execute(
                "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description)"
                " VALUES (%s, %s, %s, 'dripping_tap', 'tap drips') RETURNING id",
                (conv, contract, tenant),
            ).fetchone()[0]
            slot = next(slot_ids)
            conn.execute("INSERT INTO slot_offers (case_id, slot_id) VALUES (%s, %s)", (case, slot))
            conn.execute(
                "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
                " VALUES (%s, %s, (SELECT handyman_id FROM slots WHERE id = %s), 'held')",
                (case, slot, slot),
            )
            conn.execute(
                "INSERT INTO approvals (case_id, owner_id, amount_eur)"
                " VALUES (%s, (SELECT owner_id FROM contracts WHERE id = %s), 280)",
                (case, contract),
            )
            conn.execute(
                "INSERT INTO escalations (conversation_id, case_id, reason) VALUES (%s, %s, 'x')",
                (conv, case),
            )
            conn.execute(
                "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind)"
                " VALUES (%s, 'tenant', %s, 'test')",
                (case, tenant),
            )
            conn.execute(
                "INSERT INTO agent_events (conversation_id, turn, seq, kind) "
                "VALUES (%s, 1, 1, 'model_call')",
                (conv,),
            )
    return conn


@pytest.fixture
def agent():
    with connect_agent() as c:
        yield c


# table -> (what the agent selects, what the admin expects for tenant %(t)s)
_CONTRACTS = "SELECT contract_id FROM contract_tenants WHERE tenant_id = %(t)s"
_CASES = f"SELECT id FROM cases WHERE contract_id IN ({_CONTRACTS})"
_CONVS = "SELECT id FROM conversations WHERE tenant_id = %(t)s"
VISIBILITY = {
    "contracts": (
        "SELECT id FROM contracts",
        f"SELECT id FROM contracts WHERE id IN ({_CONTRACTS})",
    ),
    "contract_tenants": (
        "SELECT contract_id || tenant_id FROM contract_tenants",
        "SELECT contract_id || tenant_id FROM contract_tenants"
        f" WHERE contract_id IN ({_CONTRACTS})",
    ),
    "clauses": (
        "SELECT id FROM clauses",
        f"SELECT id FROM clauses WHERE contract_id IN ({_CONTRACTS})",
    ),
    "contract_terms": (
        "SELECT contract_id || field FROM contract_terms",
        f"SELECT contract_id || field FROM contract_terms WHERE contract_id IN ({_CONTRACTS})",
    ),
    "owners": (
        "SELECT id FROM owners",
        f"SELECT owner_id FROM contracts WHERE id IN ({_CONTRACTS})",
    ),
    "tenants": (
        "SELECT id FROM tenants",
        f"SELECT tenant_id FROM contract_tenants WHERE contract_id IN ({_CONTRACTS})",
    ),
    "properties": (
        "SELECT id FROM properties",
        f"SELECT property_id FROM contracts WHERE id IN ({_CONTRACTS})",
    ),
    "conversations": ("SELECT id FROM conversations", _CONVS),
    "messages": (
        "SELECT id FROM messages",
        f"SELECT id FROM messages WHERE conversation_id IN ({_CONVS})",
    ),
    "cases": ("SELECT id FROM cases", _CASES),
    "case_transitions": (
        "SELECT id FROM case_transitions",
        f"SELECT id FROM case_transitions WHERE case_id IN ({_CASES})",
    ),
    "slot_offers": (
        "SELECT case_id || '-' || slot_id FROM slot_offers",
        f"SELECT case_id || '-' || slot_id FROM slot_offers WHERE case_id IN ({_CASES})",
    ),
    "bookings": ("SELECT id FROM bookings", f"SELECT id FROM bookings WHERE case_id IN ({_CASES})"),
    "approvals": (
        "SELECT id FROM approvals",
        f"SELECT id FROM approvals WHERE case_id IN ({_CASES})",
    ),
    "escalations": (
        "SELECT id FROM escalations",
        f"SELECT id FROM escalations WHERE conversation_id IN ({_CONVS})",
    ),
}


def _ids(conn, query, params=None):
    return {r[0] for r in conn.execute(query, params)}


@pytest.mark.parametrize("table", VISIBILITY)
@pytest.mark.parametrize("tenant", ["t_01", "t_02", "t_04"])
def test_tenant_sees_exactly_their_rows(world, agent, table, tenant):
    agent_sql, admin_sql = VISIBILITY[table]
    expected = _ids(world, admin_sql, {"t": tenant})
    everything = _ids(world, agent_sql)
    with tenant_transaction(agent, tenant):
        seen = _ids(agent, agent_sql)
    assert seen == expected
    assert seen, f"{tenant} should see some {table} rows"
    assert everything - seen, f"other tenants' {table} rows exist and stay hidden"


@pytest.mark.parametrize("table", VISIBILITY)
@pytest.mark.parametrize("tenant_id", [None, "t_99", "t_01' OR '1'='1"])
def test_no_or_unknown_identity_sees_nothing(world, agent, table, tenant_id):
    agent_sql, _ = VISIBILITY[table]
    if tenant_id is None:
        with agent.transaction():
            assert _ids(agent, agent_sql) == set()
    else:
        with tenant_transaction(agent, tenant_id):
            assert _ids(agent, agent_sql) == set()


def test_setting_does_not_outlive_the_transaction(world, agent):
    with tenant_transaction(agent, "t_01"):
        assert _ids(agent, "SELECT id FROM contracts") == {"c_01"}
    with agent.transaction():
        assert _ids(agent, "SELECT id FROM contracts") == set()


def test_tenant_transaction_refuses_admin_connection(conn):
    with pytest.raises(PermissionError, match="agent_app"), tenant_transaction(conn, "t_01"):
        pass


def _other(world, sql, tenant="t_02"):
    return world.execute(sql, {"t": tenant}).fetchone()[0]


# ---------------------------------------------------------------- writes across tenants


@pytest.mark.parametrize(
    ("statement", "params"),
    [
        ("INSERT INTO conversations (tenant_id, contract_id) VALUES ('t_01', 'c_02')", {}),
        ("INSERT INTO conversations (tenant_id, contract_id) VALUES ('t_02', 'c_02')", {}),
        (
            "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description)"
            " VALUES (%(conv)s, 'c_02', 't_01', 'dripping_tap', 'x')",
            {},
        ),
        (
            "INSERT INTO messages (conversation_id, role, content) VALUES (%(conv)s, 'user', 'x')",
            {},
        ),
        (
            "INSERT INTO agent_events (conversation_id, turn, seq, kind)"
            " VALUES (%(conv)s, 9, 9, 'model_call')",
            {},
        ),
        ("INSERT INTO escalations (conversation_id, reason) VALUES (%(conv)s, 'x')", {}),
        (
            "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind)"
            " VALUES (%(case)s, 'tenant', 't_01', 'x')",
            {},
        ),
        ("INSERT INTO slot_offers (case_id, slot_id) VALUES (%(case)s, 1)", {}),
        ("INSERT INTO approvals (case_id, owner_id, amount_eur) VALUES (%(case)s, 'o_01', 1)", {}),
    ],
)
def test_cannot_write_into_another_tenants_data(world, agent, statement, params):
    params = {
        "conv": _other(world, _CONVS),
        "case": _other(world, "SELECT id FROM cases WHERE tenant_id = %(t)s"),
    }
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tenant_transaction(agent, "t_01"):
        agent.execute(statement, params)


def test_updates_to_another_tenants_case_touch_nothing(world, agent):
    case = _other(world, "SELECT id FROM cases WHERE tenant_id = %(t)s")
    with tenant_transaction(agent, "t_01"):
        cur = agent.execute("UPDATE cases SET payer = 'owner' WHERE id = %s", (case,))
        assert cur.rowcount == 0
        cur = agent.execute("UPDATE bookings SET status = 'cancelled' WHERE case_id = %s", (case,))
        assert cur.rowcount == 0


def test_approval_request_must_be_pending_and_for_own_owner(world, agent):
    own_case = _other(world, "SELECT id FROM cases WHERE tenant_id = %(t)s", "t_01")
    for owner, status in (("o_02", "pending"), ("o_01", "approved")):
        with (
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            tenant_transaction(agent, "t_01"),
        ):
            agent.execute(
                "INSERT INTO approvals (case_id, owner_id, amount_eur, status, decided_at)"
                " VALUES (%s, %s, 1, %s, CASE WHEN %s = 'pending' THEN NULL ELSE now() END)",
                (own_case, owner, status, status),
            )


# ---------------------------------------------------------------- privileges


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE approvals SET status = 'approved', decided_at = now()",  # never decide approvals
        "SELECT * FROM agent_events",  # write-only log
        "SELECT * FROM notifications",  # write-only outbox
        "SELECT phone FROM handymen",
        "SELECT * FROM schema_migrations",
        "INSERT INTO case_transitions (case_id, to_state, actor) VALUES (1, 'confirmed', 'owner')",
        "DELETE FROM cases",
        "UPDATE contract_terms SET value = '1'",
        "UPDATE cases SET contract_id = 'c_02'",
        "TRUNCATE messages",
        "ALTER TABLE cases DISABLE ROW LEVEL SECURITY",
    ],
)
def test_agent_role_lacks_privilege(world, agent, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tenant_transaction(agent, "t_01"):
        agent.execute(statement)


# ---------------------------------------------------------------- co-tenants


def test_co_tenant_shares_cases_but_not_conversations(world, agent):
    t03_case = _other(world, "SELECT id FROM cases WHERE tenant_id = %(t)s", "t_03")
    t03_conv = _other(world, _CONVS, "t_03")
    with tenant_transaction(agent, "t_04"):
        assert t03_case in _ids(agent, "SELECT id FROM cases")
        assert t03_conv not in _ids(agent, "SELECT id FROM conversations")
        assert not _ids(agent, "SELECT content FROM messages WHERE content LIKE '%t_03'")
        # ...and cannot act on the co-tenant's case from their own conversation.
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            agent.execute("UPDATE cases SET payer = 'owner' WHERE id = %s", (t03_case,))


def test_tenant_transaction_refuses_to_nest(world):
    """Inside an open transaction it would be a savepoint and the tenant would leak."""
    with psycopg.connect(get_settings().agent_database_url) as c:  # not autocommit
        c.execute("SELECT 1")  # opens an implicit transaction
        with (
            pytest.raises(RuntimeError, match="already in a transaction"),
            tenant_transaction(c, "t_01"),
        ):
            pass
