"""Apply db/migrations/*.sql in name order, each once, each in its own transaction."""

from pathlib import Path

import psycopg

from app.config import get_settings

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


def main() -> None:
    with psycopg.connect(get_settings().database_url) as conn:
        for name in migrate(conn):
            print(f"applied {name}")


if __name__ == "__main__":
    main()
