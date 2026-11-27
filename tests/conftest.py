import psycopg
import pytest

from app.config import get_settings
from data.generator.resolve import load_library, resolve
from data.seeds import load_contract_seeds, load_reference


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
    with psycopg.connect(get_settings().database_url) as c:
        yield c
