"""Generation is deterministic and the committed outputs match the seeds."""

import os
import time

import pytest

from data.generator.resolve import render_text
from data.seeds import CONTRACTS_OUT
from domain.models import ResolvedContract


def _weasyprint():
    try:
        import weasyprint  # noqa: F401
    except OSError as e:  # system libraries missing
        if os.environ.get("REQUIRE_PDF"):
            raise
        pytest.skip(f"WeasyPrint unavailable: {e}")


def _strip_pages(c: ResolvedContract) -> ResolvedContract:
    return c.model_copy(
        update={"clauses": [k.model_copy(update={"page": None}) for k in c.clauses]}
    )


def test_committed_contracts_match_seeds(resolutions):
    """Fails if a seed or wording changed without `make data`."""
    for r in resolutions:
        path = CONTRACTS_OUT / f"{r.contract.id}.json"
        committed = ResolvedContract.model_validate_json(path.read_text(encoding="utf-8"))
        assert _strip_pages(committed) == r.contract, f"{path.name} is stale: run `make data`"
        assert all(k.page for k in committed.clauses), path.name
        assert (CONTRACTS_OUT / f"{r.contract.id}.pdf").exists()


def test_quotes_are_verbatim(resolutions):
    for r in resolutions:
        clauses = {c.id: c.text for c in r.contract.clauses}
        for t in r.contract.terms:
            if t.clause_id:
                assert t.quote and t.quote in clauses[t.clause_id]


def test_resolved_contract_rejects_non_verbatim_quote(resolutions):
    c = resolutions[0].contract
    terms = [
        t.model_copy(update={"quote": t.quote + " (paraphrased)"}) if t.field == "rent_eur" else t
        for t in c.terms
    ]
    with pytest.raises(ValueError, match="not a substring"):
        ResolvedContract.model_validate(
            {**c.model_dump(), "terms": [t.model_dump() for t in terms]}
        )


def test_render_text_rejects_missing_values():
    with pytest.raises(ValueError, match="missing value"):
        render_text("[[pets]]Up to {{ n }} pets[[/pets]].", {"n": None})


def test_pdf_generation_is_byte_reproducible(resolutions, ref):
    _weasyprint()
    from data.generator.render import render_pdf

    for r in resolutions[:3]:
        first, contract = render_pdf(r, ref)
        time.sleep(1.1)  # renders in different seconds: catches embedded timestamps
        second, _ = render_pdf(r, ref)
        assert first == second, r.contract.id
        assert _strip_pages(contract) == r.contract
