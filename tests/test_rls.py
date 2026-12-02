"""RLS: a tenant sees and writes only their own data, even with raw SQL (D6, D13, D14).

Phase 2 demo: these queries run as `agent_app`, the role the agent uses, with no tool or prompt
in between.
"""

import psycopg
import pytest

from app.config import get_settings
from db.session import connect_agent, tenant_transaction
from evals.reference_flow import FREE_SLOT_FOR_CASE, act_as, book, decide, new_case, offer, session

# tenant -> contract; t_03 and t_04 are co-tenants on c_03.
WORLD = {"t_01": "c_01", "t_02": "c_02", "t_03": "c_03", "t_04": "c_03"}


@pytest.fixture
def world(seeded):
    """Give every tenant in WORLD a conversation with one of everything."""
    conn = seeded
    with conn.transaction():
        for tenant, contract in WORLD.items():
            conv, case = new_case(conn, tenant, contract)
            conn.execute(
                "INSERT INTO messages (conversation_id, role, content) VALUES (%s, 'user', %s)",
                (conv, f"private message from {tenant}"),
            )
            decide(conn, case, payer="tenant")
            (slot,) = offer(conn, case)
            book(conn, case, slot)
            conn.execute(
                "INSERT INTO approvals (case_id, owner_id, amount_eur)"
                " SELECT k.id, c.owner_id, k.estimated_cost_eur FROM cases k"
                " JOIN contracts c ON c.id = k.contract_id WHERE k.id = %s",
                (case,),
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
    "bookings": (
        "SELECT id FROM bookings",
        f"SELECT id FROM bookings WHERE case_id IN ({_CASES})",
    ),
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


def _case_of(world, tenant):
    return world.execute("SELECT id FROM cases WHERE tenant_id = %s", (tenant,)).fetchone()[0]


def _conv_of(world, tenant):
    return world.execute("SELECT id FROM conversations WHERE tenant_id = %s", (tenant,)).fetchone()[
        0
    ]


@pytest.mark.parametrize("table", VISIBILITY)
@pytest.mark.parametrize("tenant", ["t_01", "t_02", "t_04"])
def test_tenant_sees_exactly_their_rows(world, agent, table, tenant):
    agent_sql, admin_sql = VISIBILITY[table]
    expected = _ids(world, admin_sql, {"t": tenant})
    everything = _ids(world, agent_sql)
    with tenant_transaction(agent, *session(tenant)):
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
        with tenant_transaction(agent, *session(tenant_id)):
            assert _ids(agent, agent_sql) == set()


def test_setting_does_not_outlive_the_transaction(world, agent):
    with tenant_transaction(agent, *session("t_01")):
        assert _ids(agent, "SELECT id FROM contracts") == {"c_01"}
    with agent.transaction():
        assert _ids(agent, "SELECT id FROM contracts") == set()


def test_tenant_transaction_refuses_admin_connection(conn):
    with (
        pytest.raises(PermissionError, match="agent_app"),
        tenant_transaction(conn, *session("t_01")),
    ):
        pass


def test_tenant_transaction_refuses_to_nest(world):
    """Inside an open transaction it would be a savepoint and the tenant would leak."""
    with psycopg.connect(get_settings().agent_database_url) as c:  # not autocommit
        c.execute("SELECT 1")  # opens an implicit transaction
        with (
            pytest.raises(RuntimeError, match="already in a transaction"),
            tenant_transaction(c, *session("t_01")),
        ):
            pass


# ---------------------------------------------------------------- shadowing (review finding 1)


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TEMP TABLE contract_tenants (contract_id text, tenant_id text)",
        "CREATE TEMP TABLE case_state_transitions (from_state text, to_state text, actors text[])",
        "CREATE TABLE public.shadow (a int)",
        "SELECT lo_create(0)",
    ],
)
def test_agent_cannot_create_objects(world, agent, statement):
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        tenant_transaction(agent, *session("t_01")),
    ):
        agent.execute(statement)


def test_definer_functions_ignore_shadow_tables(world):
    """Even a role that can create temp tables cannot redirect the definer functions."""
    with world.transaction(force_rollback=True):
        world.execute(
            "SELECT set_config('app.tenant_id', 't_01', true),"
            " set_config('app.contract_id', 'c_01', true)"
        )
        world.execute("CREATE TEMP TABLE contract_tenants (contract_id text, tenant_id text)")
        world.execute("INSERT INTO pg_temp.contract_tenants VALUES ('c_02', 't_01')")
        assert _ids(world, "SELECT current_contract_ids()") == {"c_01"}


def test_definer_functions_are_pinned_and_not_superuser_owned(conn):
    rows = conn.execute(
        "SELECT p.proname, r.rolname, r.rolsuper, p.proconfig FROM pg_proc p"
        " JOIN pg_roles r ON r.oid = p.proowner JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = 'public' AND p.prosecdef"
    ).fetchall()
    assert rows, "expected SECURITY DEFINER functions"
    for name, owner, is_super, config in rows:
        # The output guard has its own role: it reads people, nothing the triggers need (D20).
        expected = "guard_reader" if name == "other_party_mentions" else "rls_definer"
        assert owner == expected and not is_super, name
        assert "search_path=pg_catalog, pg_temp" in (config or []), name


def test_guard_reader_reads_only_party_tables(conn):
    tables = {
        r[0]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.role_table_grants"
            " WHERE grantee = 'guard_reader'"
        )
    }
    assert tables == {"tenants", "owners", "contracts", "contract_tenants"}
    columns = conn.execute(
        "SELECT array_agg(column_name::text ORDER BY column_name) FROM"
        " information_schema.column_privileges WHERE grantee = 'guard_reader'"
        " AND table_name = 'handymen'"
    ).fetchone()[0]
    assert columns == ["id", "phone"]
    assert not conn.execute(
        "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'guard_reader'"
    ).fetchone()[0]


WEB_TABLES = {
    "tenants", "owners", "properties", "contracts", "contract_tenants", "clauses",
    "conversations", "messages", "agent_events", "cases", "case_transitions", "bookings",
    "slots", "approvals", "escalations", "notifications",
    "contract_terms",  # the database screen (D37)
    "slot_offers",  # the live view's calendar (D40)
    "owner_requests",  # requests to the owner (D42)
}  # fmt: skip
WEB_COLUMNS = {"handymen": {"id", "name", "skills", "zones"}}  # no phone (D37)


def test_web_reader_only_reads_the_tables_the_screens_show(conn):
    grants = conn.execute(
        "SELECT table_name, privilege_type FROM information_schema.role_table_grants"
        " WHERE grantee = 'web_reader'"
    ).fetchall()
    assert {t for t, _ in grants} == WEB_TABLES
    assert {p for _, p in grants} == {"SELECT"}
    assert not conn.execute(
        "SELECT count(*) FROM information_schema.column_privileges WHERE grantee = 'web_reader'"
        " AND table_name NOT IN (SELECT unnest(%s::text[]))",
        (sorted(WEB_TABLES | set(WEB_COLUMNS)),),
    ).fetchone()[0]  # no column grant on another table (repair_catalog, ...)
    for table, columns in WEB_COLUMNS.items():
        granted = conn.execute(
            "SELECT column_name FROM information_schema.column_privileges"
            " WHERE grantee = 'web_reader' AND table_name = %s",
            (table,),
        ).fetchall()
        assert {c for (c,) in granted} == columns


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE approvals SET status = 'approved', decided_at = now()",
        "INSERT INTO escalations (conversation_id, reason) VALUES (1, 'x')",
        "SELECT * FROM repair_catalog",
        "SELECT phone FROM handymen",
        "CREATE TABLE web_owned (x int)",
    ],
)
def test_web_reader_cannot_write_or_read_beyond_its_grants(migrated, statement):
    with psycopg.connect(get_settings().web_database_url, autocommit=True) as web:
        assert web.info.user == "web_reader"
        with pytest.raises(psycopg.Error):
            web.execute(statement)


def test_temp_privilege_revoked_from_agent(conn):
    assert not conn.execute(
        "SELECT has_database_privilege('agent_app', current_database(), 'TEMPORARY')"
    ).fetchone()[0]


# ---------------------------------------------------------------- writes across tenants


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO conversations (tenant_id, contract_id) VALUES ('t_01', 'c_02')",
        "INSERT INTO conversations (tenant_id, contract_id) VALUES ('t_02', 'c_02')",
        "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description)"
        " VALUES (%(conv)s, 'c_02', 't_01', 'dripping_tap', 'x')",
        "INSERT INTO messages (conversation_id, role, content) VALUES (%(conv)s, 'user', 'x')",
        "INSERT INTO agent_events (conversation_id, turn, seq, kind)"
        " VALUES (%(conv)s, 9, 9, 'model_call')",
        "INSERT INTO escalations (conversation_id, reason) VALUES (%(conv)s, 'x')",
        "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind)"
        " VALUES (%(case)s, 'tenant', 't_01', 'x')",
        "INSERT INTO approvals (case_id, owner_id, amount_eur) VALUES (%(case)s, 'o_01', 60)",
    ],
)
def test_cannot_write_into_another_tenants_data(world, agent, statement):
    params = {"conv": _conv_of(world, "t_02"), "case": _case_of(world, "t_02")}
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        tenant_transaction(agent, *session("t_01")),
    ):
        agent.execute(statement, params)


def test_updates_to_another_tenants_case_touch_nothing(world, agent):
    case = _case_of(world, "t_02")
    with tenant_transaction(agent, *session("t_01")):
        assert (
            agent.execute("UPDATE cases SET payer = 'owner' WHERE id = %s", (case,)).rowcount == 0
        )
        cur = agent.execute("UPDATE bookings SET status = 'cancelled' WHERE case_id = %s", (case,))
        assert cur.rowcount == 0


@pytest.mark.parametrize(
    ("owner", "amount", "status"),
    [("o_02", 60, "pending"), ("o_01", 60, "approved"), ("o_01", 1, "pending")],
    ids=["other-owner", "pre-approved", "wrong-amount"],
)
def test_approval_request_must_match_the_case(world, agent, owner, amount, status):
    case = _case_of(world, "t_01")  # c_01 is owned by o_01; dripping_tap costs 60
    decided = None if status == "pending" else "now()"
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        tenant_transaction(agent, *session("t_01")),
    ):
        agent.execute(
            "INSERT INTO approvals (case_id, owner_id, amount_eur, status, decided_at)"
            f" VALUES (%s, %s, %s, %s, {decided or 'NULL'})",
            (case, owner, amount, status),
        )


@pytest.mark.parametrize(
    ("recipient_type", "recipient_id"),
    [("owner", "o_02"), ("tenant", "t_02"), ("handyman", "h_04")],
)
def test_notifications_only_to_people_on_the_case(world, agent, recipient_type, recipient_id):
    case = _case_of(world, "t_01")
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        tenant_transaction(agent, *session("t_01")),
    ):
        agent.execute(
            "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind)"
            " VALUES (%s, %s, %s, 'x')",
            (case, recipient_type, recipient_id),
        )


def test_notifications_to_people_on_the_case_are_allowed(world, agent):
    case = _case_of(world, "t_01")
    with tenant_transaction(agent, *session("t_01")):
        for rtype, rid in (("tenant", "t_01"), ("owner", "o_01")):
            agent.execute(
                "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind)"
                " VALUES (%s, %s, %s, 'x')",
                (case, rtype, rid),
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
        "UPDATE cases SET estimated_cost_eur = 1",  # the estimate comes from the catalogue
        "INSERT INTO cases (conversation_id, contract_id, tenant_id, category, description,"
        " estimated_cost_eur) VALUES (1, 'c_01', 't_01', 'dripping_tap', 'x', 1)",
        "UPDATE slots SET status = 'booked'",  # slot status follows bookings only
        "TRUNCATE messages",
        "TRUNCATE agent_events",
        "ALTER TABLE cases DISABLE ROW LEVEL SECURITY",
    ],
)
def test_agent_role_lacks_privilege(world, agent, statement):
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        tenant_transaction(agent, *session("t_01")),
    ):
        agent.execute(statement)


# ---------------------------------------------------------------- co-tenants


def test_co_tenant_shares_cases_but_not_conversations(world, agent):
    t03_case, t03_conv = _case_of(world, "t_03"), _conv_of(world, "t_03")
    with tenant_transaction(agent, *session("t_04")):
        assert t03_case in _ids(agent, "SELECT id FROM cases")
        assert t03_conv not in _ids(agent, "SELECT id FROM conversations")
        assert not _ids(agent, "SELECT content FROM messages WHERE content LIKE '%t_03'")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE cases SET state = 'escalated' WHERE id = %(case)s",  # allowed edge, not own
        "INSERT INTO approvals (case_id, owner_id, amount_eur) VALUES (%(case)s, 'o_02', 60)",
        "INSERT INTO notifications (case_id, recipient_type, recipient_id, kind)"
        " VALUES (%(case)s, 'tenant', 't_04', 'x')",
    ],
)
def test_co_tenant_cannot_modify_the_others_case(world, agent, statement):
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        tenant_transaction(agent, *session("t_04")),
    ):
        agent.execute(statement, {"case": _case_of(world, "t_03")})


def test_co_tenant_cannot_cancel_the_others_booking(world, agent):
    case = _case_of(world, "t_03")
    with tenant_transaction(agent, *session("t_04")):
        cur = agent.execute("UPDATE bookings SET status = 'cancelled' WHERE case_id = %s", (case,))
        assert cur.rowcount == 0
    assert world.execute("SELECT status FROM bookings WHERE case_id = %s", (case,)).fetchone() == (
        "confirmed",
    )


def test_admin_must_state_its_actor(world):
    case = _case_of(world, "t_01")
    with (
        pytest.raises(psycopg.errors.RaiseException, match=r"app\.actor must be"),
        world.transaction(),
    ):
        world.execute("UPDATE cases SET state = 'escalated' WHERE id = %s", (case,))
    with world.transaction():
        act_as(world, "operator")
        world.execute("UPDATE cases SET state = 'escalated' WHERE id = %s", (case,))


@pytest.mark.parametrize(("actor", "victim"), [("t_01", "t_02"), ("t_04", "t_03")])
def test_cannot_offer_or_book_on_someone_elses_case(world, agent, actor, victim):
    """The victim's case is ready for both writes, so only the policy can refuse them."""
    contract = WORLD[victim]
    with world.transaction():
        _, case = new_case(world, victim, contract)
        decide(world, case, payer="tenant")
        (offered,) = offer(world, case)
        act_as(world, "agent")
        world.execute("UPDATE cases SET state = 'confirmed' WHERE id = %s", (case,))
    spare = world.execute(FREE_SLOT_FOR_CASE, {"case": case, "n": 1}).fetchone()[0]
    writes = [
        ("INSERT INTO slot_offers (case_id, slot_id) VALUES (%s, %s)", (case, spare)),
        (
            "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
            " VALUES (%s, %s, 'x', 'confirmed')",
            (case, offered),
        ),
    ]
    for statement, params in writes:
        with (
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            tenant_transaction(agent, *session(actor)),
        ):
            agent.execute(statement, params)
    with tenant_transaction(
        agent, *session(victim)
    ):  # the same writes work for the case's own tenant
        for statement, params in writes:
            agent.execute(statement, params)


# ---------------------------------------------------------------- re-review findings (D14 N1, N3)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
        " VALUES (%(case)s, %(slot)s, 'x', 'held')",
        "INSERT INTO bookings (case_id, slot_id, handyman_id, status)"
        " VALUES (%(case)s, %(slot)s, 'x', 'confirmed')",
        "INSERT INTO slot_offers (case_id, slot_id) VALUES (%(case)s, %(slot)s)",
    ],
)
def test_foreign_case_errors_reveal_nothing(world, agent, statement):
    """A foreign case answers exactly like a case that does not exist."""
    errors = []
    for case in (_case_of(world, "t_02"), 999_999):
        for slot in (1, 20):
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege) as err,
                tenant_transaction(agent, *session("t_01")),
            ):
                agent.execute(statement, {"case": case, "slot": slot})
            errors.append(str(err.value).splitlines()[0])
    assert len(set(errors)) == 1, errors


def test_co_tenant_cannot_escalate_the_others_case(world, agent):
    conv = _conv_of(world, "t_04")
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        tenant_transaction(agent, *session("t_04")),
    ):
        agent.execute(
            "INSERT INTO escalations (conversation_id, case_id, reason) VALUES (%s, %s, 'x')",
            (conv, _case_of(world, "t_03")),
        )


def test_agent_cannot_connect_to_other_databases():
    dsn = get_settings().agent_database_url.rsplit("/", 1)[0] + "/postgres"
    with pytest.raises(psycopg.OperationalError, match="permission denied"):
        psycopg.connect(dsn).close()


# ---------------------------------------------------------------- session contract (D16)


def test_tenant_with_two_contracts_sees_only_the_session_contract(world, agent):
    """E.g. a renewal or a second lease: the agent must not read the wrong contract."""
    with world.transaction():
        world.execute(
            "INSERT INTO contract_tenants (contract_id, tenant_id) VALUES ('c_02', 't_01')"
        )
    with tenant_transaction(agent, "t_01", "c_01"):
        assert _ids(agent, "SELECT DISTINCT contract_id FROM clauses") == {"c_01"}
        assert _ids(agent, "SELECT DISTINCT contract_id FROM cases") == {"c_01"}
    with tenant_transaction(agent, "t_01", "c_02"):
        assert _ids(agent, "SELECT DISTINCT contract_id FROM clauses") == {"c_02"}
        assert (
            _ids(agent, "SELECT contract_id FROM conversations") == set()
        )  # t_01's chat is on c_01


def test_contract_the_tenant_is_not_on_shows_nothing(world, agent):
    with tenant_transaction(agent, "t_01", "c_02"):
        for agent_sql, _ in VISIBILITY.values():
            assert _ids(agent, agent_sql) == set()
