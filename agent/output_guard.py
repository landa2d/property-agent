"""Output guard (rule 7, SPEC §6.5): runs on every reply before it is stored or shown.

Blocks a reply that contains a bank account number or a name, email or phone of anyone outside
the session's contract. The identifiers themselves are checked inside Postgres
(`other_party_mentions`, D20), so the agent role never reads them; this module only learns which
kinds matched. Text is normalised first so Unicode tricks (decomposed accents, zero-width
characters, non-breaking spaces) do not hide a match (D21).
"""

from __future__ import annotations

import re
import unicodedata

import psycopg

# Country code, check digits, then 11-30 alphanumerics, with optional space/dot/hyphen separators.
IBAN = re.compile(r"\b[A-Z]{2}[ .\-]?\d{2}(?:[ .\-]?[A-Z0-9]){11,30}\b")
# A Spanish account number without the country prefix: 20 digits, optionally grouped.
CCC = re.compile(r"(?<!\d)\d{4}(?:[ .\-]?\d){16}(?!\d)")


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")  # zero-width etc.
    return re.sub(r"[^\S\n]", " ", text)  # every kind of space -> a plain space


def _iban_valid(candidate: str) -> bool:
    s = re.sub(r"[ .\-]", "", candidate)
    if not 15 <= len(s) <= 34:
        return False
    rearranged = s[4:] + s[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


def bank_accounts(text: str) -> bool:
    upper = text.upper()
    if any(_iban_valid(m.group()) for m in IBAN.finditer(upper)):
        return True
    return CCC.search(text) is not None


def violations(conn: psycopg.Connection, text: str) -> list[str]:
    """Kinds of forbidden identifiers in `text`; empty means the reply may be sent.

    `conn` must be inside the session's tenant transaction.
    """
    text = normalise(text)
    found = list(conn.execute("SELECT other_party_mentions(%s)", (text,)).fetchone()[0])
    if bank_accounts(text):
        found.append("iban")
    return found
