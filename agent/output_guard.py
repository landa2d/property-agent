"""Output guard (rule 7, SPEC §6.5): runs on every reply before it is stored or shown.

Blocks a reply that contains an IBAN or a name, email or phone of anyone outside the session's
contract. The identifiers themselves are checked inside Postgres (`other_party_mentions`, D20),
so the agent role never reads them; this module only learns which kinds matched.
"""

from __future__ import annotations

import re

import psycopg

# Any IBAN (two letters, two check digits, 11-30 alphanumerics), spaced in groups of four or not.
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")


def violations(conn: psycopg.Connection, text: str) -> list[str]:
    """Kinds of forbidden identifiers in `text`; empty means the reply may be sent.

    `conn` must be inside the session's tenant transaction.
    """
    found = list(conn.execute("SELECT other_party_mentions(%s)", (text,)).fetchone()[0])
    if IBAN.search(text.upper()):
        found.append("iban")
    return found
