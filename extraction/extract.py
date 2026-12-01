"""PDF -> ResolvedContract with Claude structured output, quotes checked by code (SPEC §7, D32).

1. The PDF text is read deterministically (`pdf_text`).
2. The model returns each clause's heading and last words, and each term's status, value,
   clause and quote (`schema.ExtractionOut`).
3. Code cuts each clause's text out of the PDF text, assigns clause ids the way the generator
   does (preamble `_00`, body `_01`…, annexes `_a1`…), and checks every term: its clause exists,
   its quote is an exact substring of that clause (rule 5), its value fits the domain model.
4. Anything rejected is sent back once with the reasons. A field still rejected is stored as
   `ambiguous` on its clause (quote: the whole clause, so it stays verbatim), or `not_stated`
   when no clause can be found, so the agent escalates instead of trusting it (rule 6).
"""

from __future__ import annotations

import datetime as dt
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import anthropic
from anthropic import transform_schema
from pydantic import BaseModel, ValidationError

from agent.pricing import cost_usd
from app.config import get_settings
from domain.models import (
    FIELDS,
    Clause,
    ContractTerm,
    Parties,
    PropertyTerm,
    ResolvedContract,
    Terms,
    TermStatus,
)
from extraction.pdf_text import Document, read_pdf, squash
from extraction.schema import ClauseOut, ExtractionOut, TermOut

PROMPT = (Path(__file__).resolve().parent / "prompt.md").read_text(encoding="utf-8")
SCHEMA = transform_schema(ExtractionOut)
MAX_TOKENS = 32000


class ExtractionError(RuntimeError):
    """The contract's clauses could not be located in the PDF text, even after the retry."""


@dataclass(frozen=True)
class Meta:
    """What the property manager already knows about the PDF; not read from it."""

    id: str
    property_id: str
    owner_id: str
    tenant_ids: list[str]


@dataclass
class Call:
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    latency_ms: int
    stop_reason: str | None


@dataclass
class Result:
    contract: ResolvedContract
    rejected: dict[str, str]  # field or clause -> reason, on the first attempt
    fallback: dict[str, str]  # field -> reason, still rejected after the retry
    calls: list[Call] = field(default_factory=list)
    dropped: dict[str, str] = field(default_factory=dict)  # clause -> why it was left out

    @property
    def cost_usd(self) -> float:
        return round(sum(c.cost_usd or 0 for c in self.calls), 6)


# ---------------------------------------------------------------- model output -> contract


def cut_clauses(doc: Document, out: list[ClauseOut], cid: str) -> tuple[list[Clause], dict]:
    """Clause texts cut from the PDF text, and the problems found (key -> reason)."""
    clauses: list[Clause] = []
    problems: dict[str, str] = {}
    cursor, body, annexes = 0, 0, 0
    numbered: dict[str, str] = {}  # printed number (lowercase) -> clause id
    for c in out:
        heading, last = squash(c.heading), squash(c.last_words)
        start = doc.text.find(heading, cursor) if heading else -1
        if start < 0:
            problems[f"clause {c.number}"] = f"heading {c.heading!r} not found after the previous"
            continue
        end = doc.text.find(last, start + len(heading)) if last else -1
        if end < 0:
            problems[f"clause {c.number}"] = f"last words {c.last_words!r} not found after heading"
            continue
        if c.kind == "preamble":
            clause_id, number, supersedes = f"{cid}_00", "Preámbulo", None
        elif c.kind == "annex":
            annexes += 1
            clause_id, number = f"{cid}_a{annexes}", f"Anexo {annexes}"
            supersedes = numbered.get(c.supersedes.strip().lower())
            if supersedes is None:
                problems[f"clause {c.number}"] = f"supersedes unknown clause {c.supersedes!r}"
                continue
        else:
            body += 1
            clause_id, number, supersedes = f"{cid}_{body:02d}", c.number.strip(), None
        numbered[c.number.strip().lower()] = clause_id
        clauses.append(
            Clause(
                id=clause_id,
                number=number,
                title=c.title.strip(),
                text=doc.text[start + len(heading) : end + len(last)].lstrip(" .-—:").strip(),
                page=doc.page_at(start),
                supersedes_clause_id=supersedes,
            )
        )
        cursor = end + len(last)
    if not any(c.id.endswith("_00") for c in clauses):
        problems.setdefault("clauses", "no preamble (the parties) was listed")
    return clauses, problems


INT_FIELDS = {"rent_eur", "payment_day", "deposit_eur", "extra_guarantee_eur",
              "non_renewal_notice_days"}  # fmt: skip
DATE_FIELDS = {"start_date", "end_date"}


def _value(name: str, text: str):
    """The model's text value as a Python value, before the domain model checks it."""
    text = text.strip()
    if not text:
        return None
    if name in DATE_FIELDS:
        return text
    if name in INT_FIELDS:
        try:
            return int(text)
        except ValueError as e:
            raise ValueError(f"value {text!r} is not a whole number") from e
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"value {text!r} is not a JSON object") from e


def _checked_value(name: str, raw) -> object:
    """Validate against the domain model; returns the JSON form stored in the DB."""
    if raw is None:
        raise ValueError("stated, but no value given")
    if name == "parties":
        return Parties.model_validate(raw).model_dump(mode="json")
    if name == "property":
        return PropertyTerm.model_validate(raw).model_dump(mode="json")
    value = getattr(Terms.model_validate({name: raw}), name)
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else _plain(value)


def _plain(value):
    return value.isoformat() if isinstance(value, dt.date) else value


def build_term(name: str, t: TermOut, by_number: dict[str, Clause]) -> ContractTerm:
    """One field, checked; raises ValueError with the reason when it must be rejected."""
    if t.status == "not_stated":
        return ContractTerm(field=name, value=None, status="not_stated", clause_id=None, quote=None)
    clause = by_number.get(t.clause.strip().lower())
    if clause is None:
        raise ValueError(f"clause {t.clause!r} is not one of the listed clauses")
    quote = squash(t.quote)
    if not quote or quote not in clause.text:  # rule 5: verbatim, or rejected
        raise ValueError(f"quote is not an exact part of clause {t.clause!r}: {t.quote!r}")
    value = None
    if t.status == "stated":
        try:
            value = _checked_value(name, _value(name, t.value))
        except ValidationError as e:
            raise ValueError(f"value {t.value!r} is not valid: {e.errors()[0]['msg']}") from e
    return ContractTerm(
        field=name, value=value, status=TermStatus(t.status), clause_id=clause.id, quote=quote
    )


def _by_number(clauses: list[Clause], out: list[ClauseOut]) -> dict[str, Clause]:
    """Clauses by the label stored and by the number the model printed (paired in order)."""
    table = {c.number.lower(): c for c in clauses}
    for c, k in zip(out, clauses, strict=False):
        table.setdefault(c.number.strip().lower(), k)
    return table


def _located(out: list[ClauseOut], problems: dict) -> list[ClauseOut]:
    """The model's clauses that were found in the text, so they pair in order with the cut
    clauses (a dropped clause would otherwise shift every pairing after it)."""
    return [c for c in out if f"clause {c.number}" not in problems]


def build(
    doc: Document, out: ExtractionOut, meta: Meta, *, partial: bool = False
) -> tuple[list[Clause], dict, dict]:
    """Clauses, the accepted terms by field, and the problems (key -> reason). With `partial`
    (an upload, D37), clauses that cannot be found are left out and the terms are still built
    from the rest; a term whose clause was left out is rejected like any other."""
    clauses, problems = cut_clauses(doc, out.clauses, meta.id)
    if problems and not (partial and clauses):
        return clauses, {}, problems
    by_number = _by_number(clauses, _located(out.clauses, problems))
    terms: dict[str, ContractTerm] = {}
    for name in FIELDS:
        try:
            terms[name] = build_term(name, getattr(out.terms, name), by_number)
        except ValueError as e:
            problems[name] = str(e)
    return clauses, terms, problems


def fallback_term(name: str, t: TermOut | None, by_number: dict[str, Clause]) -> ContractTerm:
    clause = by_number.get(t.clause.strip().lower()) if t else None
    if clause is None:
        return ContractTerm(field=name, value=None, status="not_stated", clause_id=None, quote=None)
    return ContractTerm(
        field=name, value=None, status="ambiguous", clause_id=clause.id, quote=clause.text
    )


# ---------------------------------------------------------------- the model


class Extractor:
    def __init__(self, client: anthropic.Anthropic | None = None, model: str | None = None):
        settings = get_settings()
        self.client = client or anthropic.Anthropic()
        self.model = model or settings.extraction_model
        self.effort = settings.extraction_effort

    def _ask(self, messages: list, calls: list[Call]):
        started = time.monotonic()
        with self.client.messages.stream(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=PROMPT,
            messages=messages,
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
        ) as stream:
            response = stream.get_final_message()
        usage = response.usage
        calls.append(
            Call(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=cost_usd(self.model, usage),
                latency_ms=round((time.monotonic() - started) * 1000),
                stop_reason=response.stop_reason,
            )
        )
        if response.stop_reason != "end_turn":
            raise ExtractionError(f"model stopped with {response.stop_reason}")
        text = next(b.text for b in response.content if b.type == "text")
        return response, ExtractionOut.model_validate_json(text)

    def extract(self, pdf: Path, meta: Meta, *, partial: bool = False) -> Result:
        """`partial` (uploads, D37): keep the clauses that can be found instead of failing;
        the ones left out are listed in `Result.dropped`. The scored batch never uses it."""
        doc = read_pdf(pdf)
        calls: list[Call] = []
        messages = [{"role": "user", "content": f"<contract>\n{doc.text}\n</contract>"}]
        response, out = self._ask(messages, calls)
        clauses, terms, rejected = build(doc, out, meta, partial=partial)
        clause_out, final, still, dropped = out, out, {}, {}
        if rejected:
            reasons = "\n".join(f"- {k}: {v}" for k, v in rejected.items())
            messages += [
                {"role": "assistant", "content": response.content},
                {
                    "role": "user",
                    "content": "These parts were rejected:\n"
                    f"{reasons}\n\nReturn the whole extraction again with them fixed. Copy "
                    "headings, last words and quotes character for character from the text.",
                },
            ]
            _, final = self._ask(messages, calls)
            if any(k.startswith("clause") for k in rejected):  # the structure changed: redo all
                clauses, terms, still = build(doc, final, meta, partial=partial)
                clause_out = final
                dropped = {k: v for k, v in still.items() if k not in FIELDS}
                if dropped and not (partial and clauses):
                    raise ExtractionError("; ".join(f"{k}: {v}" for k, v in dropped.items()))
                still = {k: v for k, v in still.items() if k in FIELDS}
            else:
                by_number = _by_number(clauses, _located(clause_out.clauses, rejected))
                for name in rejected:
                    try:
                        terms[name] = build_term(name, getattr(final.terms, name), by_number)
                    except ValueError as e:
                        still[name] = str(e)
        by_number = _by_number(clauses, _located(clause_out.clauses, dropped))
        for name in still:
            terms[name] = fallback_term(name, getattr(final.terms, name), by_number)
        contract = ResolvedContract(
            id=meta.id,
            property_id=meta.property_id,
            owner_id=meta.owner_id,
            tenant_ids=list(meta.tenant_ids),
            clauses=clauses,
            terms=[terms[name] for name in FIELDS],
        )
        return Result(
            contract=contract, rejected=rejected, fallback=still, calls=calls, dropped=dropped
        )


def to_json(contract: ResolvedContract) -> str:
    return json.dumps(contract.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
