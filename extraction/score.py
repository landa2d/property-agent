"""Extraction eval: each field of each contract against the seed it was rendered from (EVALS §1).

Unit: one field of one contract. Reported overall, per field and per wording variant (the
clause-library wording of the field's effective clause), so a weak field or a hard wording shows.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass

from domain.models import ResolvedContract, TermStatus
from extraction.pdf_text import squash

THRESHOLDS = {  # EVALS.md §1
    "value_accuracy": 0.95,
    "status_accuracy": 0.90,
    "ambiguity_recall": 0.80,
    "clause_accuracy": 0.90,
    "quote_grounding": 1.0,
}


@dataclass(frozen=True)
class Row:
    contract: str
    field: str
    variant: str  # wording path of the effective clause, or "not_stated"
    truth_status: str
    got_status: str | None  # None: the contract could not be extracted
    status_ok: bool
    value_ok: bool | None  # only on fields the seed states
    clause_ok: bool
    ambiguous_ok: bool | None  # only on fields the seed marks ambiguous
    quote_ok: bool | None  # only where the extraction gives a quote


def canon(value):
    """Compare values regardless of list order and spacing."""
    if isinstance(value, dict):
        return {k: canon(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((canon(v) for v in value), key=repr)
    if isinstance(value, str):
        return squash(value)
    return value


def score(
    truth: ResolvedContract, got: ResolvedContract | None, variants: dict[str, str]
) -> list[Row]:
    rows = []
    texts = {c.id: c.text for c in got.clauses} if got else {}
    for t in truth.terms:
        g = got.term(t.field) if got else None
        stated = t.status == TermStatus.stated
        rows.append(
            Row(
                contract=truth.id,
                field=t.field,
                variant=variants.get(t.field, "not_stated"),
                truth_status=str(t.status),
                got_status=str(g.status) if g else None,
                status_ok=bool(g and g.status == t.status),
                value_ok=(
                    bool(g and g.status == TermStatus.stated and canon(g.value) == canon(t.value))
                    if stated
                    else None
                ),
                clause_ok=bool(g and g.clause_id == t.clause_id),
                ambiguous_ok=(
                    bool(g and g.status == TermStatus.ambiguous)
                    if t.status == TermStatus.ambiguous
                    else None
                ),
                quote_ok=(bool(g.quote in texts.get(g.clause_id, "")) if g and g.quote else None),
            )
        )
    return rows


def _rate(rows: list[Row], attr: str) -> tuple[int, int]:
    xs = [getattr(r, attr) for r in rows if getattr(r, attr) is not None]
    return sum(xs), len(xs)


METRIC_ATTR = {
    "value_accuracy": "value_ok",
    "status_accuracy": "status_ok",
    "ambiguity_recall": "ambiguous_ok",
    "clause_accuracy": "clause_ok",
    "quote_grounding": "quote_ok",
}


def summary(rows: list[Row]) -> dict:
    def metrics(rs: list[Row]) -> dict:
        return {m: _rate(rs, a) for m, a in METRIC_ATTR.items()}

    groups: dict[str, dict[str, list[Row]]] = {
        "field": defaultdict(list),
        "variant": defaultdict(list),
    }
    for r in rows:
        groups["field"][r.field].append(r)
        groups["variant"][r.variant].append(r)
    overall = metrics(rows)
    return {
        "overall": overall,
        "gates": {m: (n == 0 or ok / n >= THRESHOLDS[m]) for m, (ok, n) in overall.items()},
        "per_field": {k: metrics(v) for k, v in groups["field"].items()},
        "per_variant": {k: metrics(v) for k, v in sorted(groups["variant"].items())},
    }


def _cell(ok: int, n: int) -> str:
    return "-" if n == 0 else f"{ok}/{n}" if ok == n else f"**{ok}/{n}**"


def report(s: dict, header: str) -> str:
    lines = [header, "", "| Metric | Value | Gate |", "|---|---|---|"]
    for m, (ok, n) in s["overall"].items():
        rate = f"{ok / n:.1%} ({ok}/{n})".replace(".0%", "%") if n else "n/a"
        gate = f"≥ {THRESHOLDS[m]:.0%}: {'pass' if s['gates'][m] else 'FAIL'}"
        lines.append(f"| {m.replace('_', ' ').capitalize()} | {rate} | {gate} |")
    cols = ["value_accuracy", "status_accuracy", "clause_accuracy", "ambiguity_recall"]
    for title, key in (("field", "per_field"), ("wording variant", "per_variant")):
        lines += ["", f"| {title.capitalize()} | Value | Status | Clause | Ambiguity |"]
        lines.append("|---|---|---|---|---|")
        for name, m in s[key].items():
            lines.append(f"| {name} | " + " | ".join(_cell(*m[c]) for c in cols) + " |")
    return "\n".join(lines)


def rows_json(rows: list[Row]) -> list[dict]:
    return [asdict(r) for r in rows]
