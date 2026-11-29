"""Apply db/migrations/*.sql in name order, each once, each in its own transaction."""

from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from app.config import Settings, get_settings

MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def migrate(conn: psycopg.Connection, directory: Path = MIGRATIONS) -> list[str]:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(filename text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    conn.commit()
    applied = {r[0] for r in conn.execute("SELECT filename FROM schema_migrations")}
    done = []
    for path in sorted(directory.glob("*.sql")):
        if path.name in applied:
            continue
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (path.name,))
        done.append(path.name)
    return done


def set_password(conn: psycopg.Connection, role: str, url: str, variable: str) -> None:
    """A login role's password lives in its connection URL, not in a migration."""
    info = conninfo_to_dict(url)
    if info.get("user") != role or not info.get("password"):
        raise ValueError(f"{variable} must connect as {role} with a password")
    conn.execute(
        sql.SQL("ALTER ROLE {} PASSWORD {}").format(
            sql.Identifier(role), sql.Literal(info["password"])
        )
    )
    conn.commit()


def set_role_passwords(conn: psycopg.Connection, settings: Settings) -> None:
    set_password(conn, "agent_app", settings.agent_database_url, "AGENT_DATABASE_URL")
    set_password(conn, "web_reader", settings.web_database_url, "WEB_DATABASE_URL")


def main() -> None:
    settings = get_settings()
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        for name in migrate(conn):
            print(f"applied {name}")
        set_role_passwords(conn, settings)


if __name__ == "__main__":
    main()
