"""Read-only database access for the screens and the JSON API (D21 L5, D26).

`web_reader` can read the tables the screens show and write nothing (its transactions are
read-only by default and it holds no write grant). Owner decisions are the one write the web
layer makes; they go through `db.approvals` on the admin role.
"""

import psycopg

from app.config import get_settings

WEB_ROLE = "web_reader"


def connect_web() -> psycopg.Connection:
    return psycopg.connect(get_settings().web_database_url, autocommit=True)
