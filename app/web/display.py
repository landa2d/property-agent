"""How values look on the management screens (D33, D37): readable terms and names, and static
files whose URL changes when they do, so a browser never keeps an old stylesheet."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

STATIC = Path(__file__).parent / "static"
_PARTICLES = {"de", "del", "la", "las", "los", "y", "e", "da", "do", "dos", "van", "von"}


def static_url(name: str) -> str:
    """`/static/style.css?v=<mtime>`: a changed file is a new URL, never a stale cache."""
    try:
        version = int((STATIC / name).stat().st_mtime)
    except OSError:
        version = 0
    return f"/static/{name}?v={version}"


def person(name: str | None) -> str:
    """A name written all in capitals, as leases often do, in normal case for reading:
    'MARIA SOLEDAD REY DE LA ROSA' -> 'Maria Soledad Rey de la Rosa'. Display only."""
    if not name or name != name.upper():
        return name or ""
    words = re.split(r"(\s+|-)", name.lower())
    out = []
    for i, w in enumerate(words):
        out.append(w if (w in _PARTICLES and i > 0) or not w.strip(" -") else w.capitalize())
    return "".join(out)


def _date(value: str) -> str:
    try:
        return dt.date.fromisoformat(value).strftime("%-d %b %Y")
    except (TypeError, ValueError):
        return str(value)


def _eur(value) -> str:
    return f"{value:,} €" if isinstance(value, int) else str(value)


PERMISSION = {
    "prohibited": "Not allowed",
    "allowed": "Allowed",
    "owner_written_consent": "Only with the owner's written consent",
}


def facts(terms: dict) -> list[dict]:
    """The lease at a glance, from its terms by field: [{label, text, status}]. A term the
    lease does not settle shows its status instead of a value."""

    def fact(label: str, field: str, render) -> dict:
        t = terms[field]
        if t.status != "stated":
            return {"label": label, "text": "", "status": str(t.status)}
        return {"label": label, "text": render(t.value), "status": "stated"}

    def term(_):
        start, end = terms["start_date"], terms["end_date"]
        left = _date(start.value) if start.status == "stated" else "?"
        right = _date(end.value) if end.status == "stated" else "?"
        return f"{left} → {right}"

    def rent(v):
        day = terms["payment_day"]
        due = f", due on day {day.value}" if day.status == "stated" else ""
        return f"{_eur(v)} / month{due}"

    def deposit(v):
        extra = terms["extra_guarantee_eur"]
        more = (
            f" + {_eur(extra.value)} guarantee" if extra.status == "stated" and extra.value else ""
        )
        return f"{_eur(v)}{more}"

    def pets(v):
        text = PERMISSION.get(v.get("policy"), str(v.get("policy")))
        if v.get("max_pets"):
            text += f", up to {v['max_pets']}"
        if v.get("species"):
            text += f" ({', '.join(v['species'])})"
        return text

    def subletting(v):
        text = PERMISSION.get(v.get("subletting"), str(v.get("subletting")))
        if v.get("max_occupants"):
            text += f" · max {v['max_occupants']} people"
        return text

    return [
        fact("Term", "start_date", term),
        fact("Rent", "rent_eur", rent),
        fact("Deposit", "deposit_eur", deposit),
        fact("Pets", "pets", pets),
        fact("Subletting", "subletting_and_occupants", subletting),
    ]
