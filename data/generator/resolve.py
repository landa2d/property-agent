"""Seed -> ResolvedContract, deterministically, with no PDF involved.

Each clause wording is a Jinja template whose `[[field]]...[[/field]]` markers delimit the
verbatim quote for a field. The effective clause for a field is the last clause (annexes come
after the body) that marks it. Every mismatch between seed and library is an error: the seed is
the ground truth and the PDF must say exactly what the seed says.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import jinja2
import yaml
from pydantic import BaseModel

from data.generator.text import FILTERS, ordinal_word, roman
from data.seeds import ROOT, Reference
from domain.models import (
    FIELDS,
    Clause,
    ContractSeed,
    ContractTerm,
    Parties,
    PropertyTerm,
    ResolvedContract,
    TermStatus,
)

LIBRARY_DIR = ROOT / "clause_library"

_MARKER = re.compile(r"\[\[(\w+)\]\](.*?)\[\[/\1\]\]")
_ANY_MARKER = re.compile(r"\[\[/?\w+\]\]")
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")


@dataclass(frozen=True)
class Wording:
    path: str  # "pets/prohibited/b" or "rent/a"
    kind: str
    variant: str | None
    status: TermStatus  # stated | ambiguous
    value: dict | None  # part of the field value this wording fixes
    title: str
    template: str
    preamble: bool


def load_library(library_dir: Path = LIBRARY_DIR) -> dict[str, Wording]:
    lib: dict[str, Wording] = {}
    for path in sorted(library_dir.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        kind, preamble = doc["kind"], doc.get("preamble", False)
        groups = (
            [(None, {}, doc["wordings"])]
            if "wordings" in doc
            else [(name, v, v["wordings"]) for name, v in doc["variants"].items()]
        )
        for variant, spec, wordings in groups:
            for wid, w in wordings.items():
                p = "/".join(x for x in (kind, variant, wid) if x)
                lib[p] = Wording(
                    path=p,
                    kind=kind,
                    variant=variant,
                    status=TermStatus(spec.get("status", "stated")),
                    value=spec.get("value"),
                    title=w["title"],
                    template=w["text"],
                    preamble=preamble,
                )
    return lib


@dataclass(frozen=True)
class Resolution:
    contract: ResolvedContract
    effective: dict[str, Wording]  # field -> wording of its effective clause
    seed: ContractSeed


def _no_none(value):
    """A template that prints a missing (None) value is a seed/wording mismatch."""
    if value is None:
        raise ValueError("clause template printed a missing value (None)")
    return value


_ENV = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False, finalize=_no_none)
_ENV.filters.update(FILTERS)


def render_text(template: str, ctx: dict) -> tuple[str, dict[str, str]]:
    """Render a clause template; return (clean text, {field: verbatim quote})."""
    raw = _ENV.from_string(template).render(ctx)
    paragraphs = []
    quotes: dict[str, str] = {}
    for para in _PARAGRAPH_BREAK.split(raw.strip()):
        line = " ".join(x.strip() for x in para.splitlines() if x.strip())
        for m in _MARKER.finditer(line):
            field, quote = m.group(1), m.group(2)
            if field in quotes or _ANY_MARKER.search(quote):
                raise ValueError(f"marker {field!r} repeated or nested")
            quotes[field] = quote
        paragraphs.append(_ANY_MARKER.sub("", line))
    text = "\n\n".join(paragraphs)
    if "[[" in text:
        raise ValueError(f"unbalanced marker in: {text[:80]}...")
    return text, quotes


def number_label(style: str, n: int) -> str:
    return {"arabic": str(n), "clause": str(n), "roman": roman(n)}.get(style, ordinal_word(n))


def _json(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value.isoformat() if hasattr(value, "isoformat") else value


def resolve(seed: ContractSeed, ref: Reference, lib: dict[str, Wording]) -> Resolution:
    cid = seed.id
    owner = ref.owners[seed.owner_id]
    prop = ref.properties[seed.property_id]
    tenants = [ref.tenants[t] for t in seed.tenant_ids]
    if prop.owner_id != owner.id:
        raise ValueError(f"{cid}: property {prop.id} belongs to {prop.owner_id}, not {owner.id}")

    annex_by_kind = {}
    for annex in seed.annexes:
        annex_by_kind[lib[annex.wording].kind] = annex

    base_ctx = dict(owner=owner, tenants=tenants, prop=prop, signed=seed.signed)
    clauses: list[Clause] = []
    quotes: dict[str, dict[str, str]] = {}  # clause id -> {field: quote}
    wording_of: dict[str, Wording] = {}  # clause id -> wording
    kind_to_clause: dict[str, str] = {}

    numbered = 0
    for ref_ in seed.clauses:
        w = lib.get(ref_.wording)
        if w is None:
            raise ValueError(f"{cid}: unknown wording {ref_.wording!r}")
        if w.kind in kind_to_clause:
            raise ValueError(f"{cid}: two clauses of kind {w.kind!r}")
        if w.preamble:
            clause_id, number = f"{cid}_00", "Preámbulo"
        else:
            numbered += 1
            clause_id, number = f"{cid}_{numbered:02d}", number_label(seed.numbering, numbered)
        terms = seed.terms
        if w.kind in annex_by_kind:  # superseded clause shows the old values
            terms = terms.model_copy(update=annex_by_kind[w.kind].previous)
        text, q = render_text(w.template, {**base_ctx, "t": terms, "annex_signed": None})
        clauses.append(Clause(id=clause_id, number=number, title=w.title, text=text))
        quotes[clause_id], wording_of[clause_id] = q, w
        kind_to_clause[w.kind] = clause_id

    for i, annex in enumerate(seed.annexes, start=1):
        w = lib[annex.wording]
        if w.kind not in kind_to_clause:
            raise ValueError(f"{cid}: annex {annex.wording} supersedes no clause")
        clause_id = f"{cid}_a{i}"
        ctx = {**base_ctx, "t": seed.terms, "annex_signed": annex.signed}
        text, q = render_text(w.template, ctx)
        clauses.append(
            Clause(
                id=clause_id,
                number=f"Anexo {i}",
                title=w.title,
                text=text,
                supersedes_clause_id=kind_to_clause[w.kind],
            )
        )
        quotes[clause_id], wording_of[clause_id] = q, w

    effective_clause: dict[str, str] = {}
    for clause in clauses:  # later clauses (annexes) override earlier ones
        for field in quotes[clause.id]:
            if field not in FIELDS:
                raise ValueError(f"{cid}: unknown field marker {field!r}")
            effective_clause[field] = clause.id

    computed = {
        "parties": Parties(
            owner=owner.name,
            owner_representative=owner.proxy_name,
            tenants=[t.name for t in tenants],
        ),
        "property": PropertyTerm(address=prop.address),
    }
    terms: list[ContractTerm] = []
    effective: dict[str, Wording] = {}
    for field in FIELDS:
        value = computed.get(field) or getattr(seed.terms, field)
        clause_id = effective_clause.get(field)
        if clause_id is None:
            if value is not None or field in seed.ambiguous:
                raise ValueError(f"{cid}: {field} has a value but no clause states it")
            terms.append(
                ContractTerm(
                    field=field, value=None, status="not_stated", clause_id=None, quote=None
                )
            )
            continue
        w = wording_of[clause_id]
        effective[field] = w
        if field in seed.ambiguous:
            if w.status != TermStatus.ambiguous:
                raise ValueError(f"{cid}: {field} is ambiguous but {w.path} is not")
            status, value = TermStatus.ambiguous, None
        else:
            if w.status == TermStatus.ambiguous:
                raise ValueError(f"{cid}: {w.path} is ambiguous; list {field} in `ambiguous`")
            if value is None:
                raise ValueError(f"{cid}: {w.path} states {field} but the seed has no value")
            status, value = TermStatus.stated, _json(value)
            for k, expected in (w.value or {}).items():
                if value.get(k) != expected:
                    raise ValueError(f"{cid}: {field}.{k}={value.get(k)!r} contradicts {w.path}")
        terms.append(
            ContractTerm(
                field=field,
                value=value,
                status=status,
                clause_id=clause_id,
                quote=quotes[clause_id][field],
            )
        )

    contract = ResolvedContract(
        id=cid,
        property_id=prop.id,
        owner_id=owner.id,
        tenant_ids=list(seed.tenant_ids),
        clauses=clauses,
        terms=terms,
    )
    return Resolution(contract=contract, effective=effective, seed=seed)
