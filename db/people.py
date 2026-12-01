"""Contact details added from the screens to people whose lease did not hold them (D37).

Only empty fields can be filled: what the seeds or an earlier edit set is never overwritten
here. The output guard tells people apart by email and by the last 9 digits of a phone, so a
value someone else already has is refused, like a clashing name at upload.
"""

from __future__ import annotations

import re

import psycopg

PLACEHOLDER_NAME = re.compile(r"(Tenant|Owner) of c_u\d+")
PLACEHOLDER_ADDRESS = re.compile(r"Address not read \(c_u\d+\)")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
PHONE_CHARS = re.compile(r"[+0-9 ().\-]+")
TABLES = {"tenant": "tenants", "owner": "owners"}


def name_check(
    conn: psycopg.Connection, name: str, role: str, exclude: str = ""
) -> tuple[str, str]:
    """Whether a person's name can be used, as (verdict, detail):
    - ("ok", "")
    - ("same", id): exactly the name of an existing person of that role, so the same person
    - ("short", reason) or ("clash", other name): it would confuse the output guard, which
      tells people apart by whole-word names (D6, D37 review M1).
    A representative (`role` "proxy") is never "same": the guard would block their name on
    every other owner's contract."""
    words = [w for w in re.split(r"\W+", name) if w]
    if len(words) < 2 or sum(len(w) for w in words) < 5:
        return "short", "is too short to be a full name"
    if role in TABLES:
        same = conn.execute(
            f"SELECT id FROM {TABLES[role]} WHERE guard_words(name) = guard_words(%s)"
            " AND id <> %s LIMIT 1",
            (name, exclude),
        ).fetchone()
        if same:
            return "same", same[0]
    clash = conn.execute(
        "SELECT p.name FROM (SELECT id, name FROM tenants UNION ALL SELECT id, name FROM owners"
        " UNION ALL SELECT id, proxy_name FROM owners WHERE proxy_name IS NOT NULL) p"
        " WHERE p.id <> %s AND (position(guard_words(p.name) IN guard_words(%s)) > 0"
        " OR position(guard_words(%s) IN guard_words(p.name)) > 0) LIMIT 1",
        (exclude, name, name),
    ).fetchone()
    return ("clash", clash[0]) if clash else ("ok", "")


class ContactError(ValueError):
    """Shown to the person filling the form."""


def clean(
    email: str = "", phone: str = "", name: str = "", address: str = "", zone: str = ""
) -> dict[str, str]:
    """The fields given, checked; empty means not given."""
    values = {}
    email, phone, name, address = email.strip(), phone.strip(), name.strip(), address.strip()
    if zone.strip():
        values["zone"] = zone.strip()
    if name:
        if len(name) > 120:
            raise ContactError("The name is too long.")
        values["name"] = name
    if address:
        if len(address) > 200:
            raise ContactError("The address is too long.")
        values["address"] = address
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


def fill(conn: psycopg.Connection, role: str, person_id: str, values: dict[str, str]) -> dict:
    """Set the empty fields of one tenant or owner, or the unread address of a property.
    Returns what was written (a property also gets its zone). Admin role, in a transaction."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        raise RuntimeError("fill must run inside a transaction")
    if role == "property":
        return _fill_property(conn, person_id, values)
    if "address" in values or "zone" in values:
        raise ContactError("Only a property has an address or a zone.")
    table = TABLES.get(role)
    if table is None:
        raise ContactError(f"Unknown role {role!r}.")
    row = conn.execute(
        f"SELECT email, phone, name FROM {table} WHERE id = %s FOR UPDATE", (person_id,)
    ).fetchone()
    if row is None:
        raise ContactError("No such person.")
    current = dict(zip(("email", "phone", "name"), row, strict=True))
    for field in values:
        if field == "name" and not PLACEHOLDER_NAME.fullmatch(current["name"]):
            raise ContactError("The name is already set; it is not changed here.")
        if field != "name" and current[field].strip():
            raise ContactError(f"The {field} is already set; it is not changed here.")
    if "name" in values:
        verdict, detail = name_check(conn, values["name"], role, exclude=person_id)
        if verdict == "short":
            raise ContactError(f"{values['name']!r} {detail}.")
        if verdict in ("same", "clash"):
            other = detail if verdict == "clash" else f"{role} {detail}"
            raise ContactError(
                f"{values['name']!r} is too close to {other!r}, already in the database: the "
                "reply guard tells people apart by name. Add a second surname or a middle name."
            )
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
    return values


def _fill_property(conn: psycopg.Connection, property_id: str, values: dict[str, str]) -> dict:
    """An unread address (a placeholder), or the handyman zone of a property no zone covers."""
    from extraction.onboard import UNASSIGNED, ZONES, zone_for  # the zones live with the upload

    if not values or set(values) - {"address", "zone"}:
        raise ContactError("A property only takes an address or a zone here.")
    row = conn.execute(
        "SELECT address, zone FROM properties WHERE id = %s FOR UPDATE", (property_id,)
    ).fetchone()
    if row is None:
        raise ContactError("No such property.")
    written: dict[str, str] = {}
    if "address" in values:
        if not PLACEHOLDER_ADDRESS.fullmatch(row[0]):
            raise ContactError("The address is already set; it is not changed here.")
        written["address"] = values["address"]
    if "zone" in values:
        if row[1] != UNASSIGNED:
            raise ContactError("The zone is already set; it is not changed here.")
        if values["zone"] not in ZONES:
            raise ContactError(f"Unknown zone {values['zone']!r}.")
        written["zone"] = values["zone"]
    elif (
        "address" in values
        and row[1] == UNASSIGNED
        and (zone := zone_for(values["address"])) != UNASSIGNED
    ):
        written["zone"] = zone  # handymen can go now
    sets = ", ".join(f"{field} = %s" for field in written)  # names from this function
    conn.execute(f"UPDATE properties SET {sets} WHERE id = %s", (*written.values(), property_id))
    return written
