"""Contact details added from the screens to people whose lease did not hold them (D37).

Only empty fields can be filled: what the seeds or an earlier edit set is never overwritten
here. The output guard tells people apart by email and by the last 9 digits of a phone, so a
value someone else already has is refused, like a clashing name at upload.
"""

from __future__ import annotations

import re

import psycopg

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
PHONE_CHARS = re.compile(r"[+0-9 ().\-]+")
TABLES = {"tenant": "tenants", "owner": "owners"}


class ContactError(ValueError):
    """Shown to the person filling the form."""


def clean(email: str, phone: str) -> dict[str, str]:
    """The fields given, checked; empty means not given."""
    values = {}
    email, phone = email.strip(), phone.strip()
    if email:
        if len(email) > 254 or not EMAIL.fullmatch(email):
            raise ContactError(f"{email!r} is not an email address.")
        values["email"] = email
    if phone:
        digits = re.sub(r"\D", "", phone)
        if len(phone) > 30 or not PHONE_CHARS.fullmatch(phone) or not 9 <= len(digits) <= 15:
            raise ContactError(f"{phone!r} is not a phone number (9 to 15 digits).")
        values["phone"] = phone
    if not values:
        raise ContactError("Nothing to save: fill in at least one field.")
    return values


def fill(conn: psycopg.Connection, role: str, person_id: str, values: dict[str, str]) -> None:
    """Set the empty fields of one tenant or owner. Admin role, inside a transaction."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        raise RuntimeError("fill must run inside a transaction")
    table = TABLES.get(role)
    if table is None:
        raise ContactError(f"Unknown role {role!r}.")
    row = conn.execute(
        f"SELECT email, phone FROM {table} WHERE id = %s FOR UPDATE", (person_id,)
    ).fetchone()
    if row is None:
        raise ContactError("No such person.")
    current = dict(zip(("email", "phone"), row, strict=True))
    for field in values:
        if current[field].strip():
            raise ContactError(f"The {field} is already set; it is not changed here.")
    if (
        "email" in values
        and conn.execute(
            "SELECT 1 FROM (SELECT id, email FROM tenants UNION ALL SELECT id, email FROM owners) p"
            " WHERE lower(p.email) = lower(%s) AND p.id <> %s",
            (values["email"], person_id),
        ).fetchone()
    ):
        raise ContactError("Someone else already has that email.")
    if (
        "phone" in values
        and conn.execute(
            "SELECT 1 FROM (SELECT id, phone FROM tenants UNION ALL SELECT id, phone FROM owners"
            " UNION ALL SELECT id, phone FROM handymen) p"
            " WHERE p.id <> %s AND length(regexp_replace(p.phone, '\\D', '', 'g')) >= 9"
            " AND right(regexp_replace(p.phone, '\\D', '', 'g'), 9)"
            " = right(regexp_replace(%s, '\\D', '', 'g'), 9)",
            (person_id, values["phone"]),
        ).fetchone()
    ):
        raise ContactError("Someone else already has that phone number.")
    sets = ", ".join(f"{field} = %s" for field in values)  # field names from `clean`, not input
    conn.execute(f"UPDATE {table} SET {sets} WHERE id = %s", (*values.values(), person_id))
