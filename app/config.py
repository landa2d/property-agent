"""Application settings, read from the environment.

Model IDs live here and only here (CLAUDE.md, D8b). Every value can be overridden by an
environment variable of the same name.
"""

import datetime as dt
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    database_url: str  # admin role: migrations, seed loader, owner decisions
    agent_database_url: str  # agent_app role: RLS applies (D6, D13)
    web_database_url: str  # web_reader role: read-only, for the screens and the API (D26)
    agent_model: str
    agent_effort: str  # output_config.effort for agent calls (latency vs quality, D8c)
    extraction_model: str
    extraction_effort: str  # output_config.effort for extraction calls (D32)
    contract_source: str  # seed | extracted: which contracts the DB is loaded with (D32)
    uploads_dir: Path  # leases added from the screens, never committed (D37)
    sim_model: str
    judge_model: str
    # The agent's 'today' (D17): pinned in tests and evals, the real date otherwise. No code
    # reads the system clock directly.
    today: dt.date


def _madrid_today() -> dt.date:
    return dt.datetime.now(ZoneInfo("Europe/Madrid")).date()


def get_settings() -> Settings:
    """Read settings from the environment on every call, so tests can override them."""
    env = os.environ.get
    return Settings(
        database_url=env(
            "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/property_agent"
        ),
        agent_database_url=env(
            "AGENT_DATABASE_URL",
            "postgresql://agent_app:agent_app@localhost:5432/property_agent",  # local dev only
        ),
        web_database_url=env(
            "WEB_DATABASE_URL",
            "postgresql://web_reader:web_reader@localhost:5432/property_agent",  # local dev only
        ),
        agent_model=env("AGENT_MODEL", "claude-sonnet-5-5"),
        agent_effort=env("AGENT_EFFORT", "medium"),
        extraction_model=env("EXTRACTION_MODEL", "claude-opus-5-5"),
        extraction_effort=env("EXTRACTION_EFFORT", "high"),
        contract_source=env("CONTRACT_SOURCE", "seed"),
        uploads_dir=Path(env("UPLOADS_DIR", str(ROOT / "data" / "uploads"))),
        sim_model=env("SIM_MODEL", "claude-haiku-5-5"),
        judge_model=env("JUDGE_MODEL", "claude-haiku-5-5"),
        today=dt.date.fromisoformat(env("TODAY")) if env("TODAY") else _madrid_today(),
    )
