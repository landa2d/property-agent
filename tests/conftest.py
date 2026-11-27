import os

import psycopg
import pytest

from app.config import get_settings
from data.generator.resolve import load_library, resolve
from data.seeds import load_contract_seeds, load_reference
from db.migrate import migrate, set_agent_password

# Fail fast on a lock instead of hanging the suite.
os.environ.setdefault("PGOPTIONS", "-c lock_timeout=5s -c statement_timeout=20s")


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


@pytest.fixture
def conn():
    """Admin connection, autocommit: each `transaction()` block really commits.

    Migrates first, so a fresh database works without running `db.migrate` by hand.
    """
    settings = get_settings()
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        migrate(c)
        set_agent_password(c, settings.agent_database_url)
        yield c
