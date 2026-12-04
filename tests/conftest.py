import os

import psycopg
import pytest

from app.config import get_settings
from data.generator.resolve import load_library, resolve
from data.seeds import load_contract_seeds, load_reference
from db.migrate import migrate, set_role_passwords
from db.seed import load_contracts, seed

# Fail fast on a lock instead of hanging the suite.
os.environ.setdefault("PGOPTIONS", "-c lock_timeout=5s -c statement_timeout=20s")
# A fixed "today" (D17): the Saturday before the seeded calendar starts.
os.environ.setdefault("TODAY", "2026-11-28")


@pytest.fixture(scope="session")
def ref():
    return load_reference()


@pytest.fixture(scope="session")
def lib():
    return load_library()


@pytest.fixture(scope="session")
def seeds():
    return load_contract_seeds()


@pytest.fixture(scope="session")
def resolutions(seeds, ref, lib):
    return [resolve(s, ref, lib) for s in seeds]


@pytest.fixture(scope="session")
def migrated():
    """Apply migrations once per test session, so a fresh database works out of the box."""
    settings = get_settings()
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        migrate(c)
        set_role_passwords(c, settings)


@pytest.fixture
def conn(migrated):
    """Admin connection, autocommit: each `transaction()` block really commits."""
    with psycopg.connect(get_settings().database_url, autocommit=True) as c:
        yield c


@pytest.fixture
def seeded(conn, ref):
    """Admin connection on a database reloaded with the seeds (operational data wiped)."""
    seed(conn, ref, load_contracts(), reset=True)
    return conn


@pytest.fixture(autouse=True)
def no_model_in_tests():
    """Routes that take the agent get the stub unless a test sets its own: a background notice
    (D38) must never call Claude, which works where a login exists and fails in CI."""
    from agent.stub import StubAgent
    from app.api.conversations import get_agent
    from app.main import app

    app.dependency_overrides.setdefault(get_agent, StubAgent)
    yield
    app.dependency_overrides.pop(get_agent, None)
