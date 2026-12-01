"""Extraction (D32): PDF text, the model output checked by code, retry and fallback, scoring.

The model is replaced by a scripted client that returns outputs built from the ground truth
(and broken versions of them), so every path runs without an API key.
"""

import json
from types import SimpleNamespace

import pytest

from data.generator.render import _heading
from data.seeds import CONTRACTS_OUT
from db import seed as seed_module
from db.seed import load_contracts, seed
from domain.models import FIELDS, ResolvedContract
from extraction.extract import ExtractionError, Extractor, Meta
from extraction.pdf_text import read_pdf, squash
from extraction.schema import ExtractionOut
from extraction.score import score, summary

TRUTHS = {c.id: c for c in load_contracts(CONTRACTS_OUT)}

# ---------------------------------------------------------------- a scripted model


class Script:
    """Stands in for anthropic.Anthropic: each call returns the next scripted output."""

    def __init__(self, *outputs: ExtractionOut):
        self.outputs = list(outputs)
        self.requests: list[dict] = []
        self.messages = self

    def stream(self, **kw):
        self.requests.append(kw)
        out = self.outputs.pop(0)
        message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=out.model_dump_json())],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=6000, output_tokens=3000),
        )
        return _Ctx(message)


class _Ctx:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


def _text(value) -> str:
    """The ground-truth value as the model writes it."""
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else str(value)


def oracle(cid: str, seeds) -> ExtractionOut:
    """What a perfect model returns for this contract."""
    truth = TRUTHS[cid]
    heading = _heading(next(s for s in seeds if s.id == cid).numbering)
    by_id = {c.id: c for c in truth.clauses}
    clauses = []
    for c in truth.clauses:
        annex = c.supersedes_clause_id is not None
        clauses.append({
            "kind": "preamble" if c.id.endswith("_00") else "annex" if annex else "clause",
            "heading": f"{c.number.upper()} — {c.title.upper()}" if annex else heading(c),
            "number": c.number,
            "title": c.title,
            "last_words": " ".join(squash(c.text).split()[-8:]),
            "supersedes": by_id[c.supersedes_clause_id].number if annex else "",
        })  # fmt: skip
    terms = {}
    for t in truth.terms:
        clause = by_id[t.clause_id].number if t.clause_id else ""
        terms[t.field] = {
            "status": str(t.status), "clause": clause, "quote": t.quote or "",
            "value": _text(t.value),
        }  # fmt: skip
    return ExtractionOut.model_validate({"clauses": clauses, "terms": terms})


def with_term(out: ExtractionOut, field: str, **changes) -> ExtractionOut:
    data = json.loads(out.model_dump_json())
    data["terms"][field].update(changes)
    return ExtractionOut.model_validate(data)


def run(cid: str, *outputs: ExtractionOut, partial: bool = False):
    t = TRUTHS[cid]
    client = Script(*outputs)
    result = Extractor(client=client, model="claude-opus-5-5").extract(
        CONTRACTS_OUT / f"{cid}.pdf",
        Meta(t.id, t.property_id, t.owner_id, list(t.tenant_ids)),
        partial=partial,
    )
    return result, client


# ---------------------------------------------------------------- PDF text


def test_every_clause_and_quote_is_in_the_pdf_text_verbatim():
    for cid, truth in TRUTHS.items():
        doc = read_pdf(CONTRACTS_OUT / f"{cid}.pdf")
        assert "Página" not in doc.text, "the page footer is dropped"
        for c in truth.clauses:
            assert squash(c.text) in doc.text, (cid, c.id)
            assert doc.page_at(doc.text.index(squash(c.text))) == c.page, (cid, c.id)


# ---------------------------------------------------------------- the pipeline


@pytest.mark.parametrize("cid", sorted(TRUTHS))
def test_a_perfect_model_output_reproduces_the_ground_truth(cid, seeds):
    result, client = run(cid, oracle(cid, seeds))
    got, truth = result.contract, TRUTHS[cid]
    assert len(client.requests) == 1 and not result.rejected and not result.fallback
    assert [(c.id, c.supersedes_clause_id, c.page) for c in got.clauses] == [
        (c.id, c.supersedes_clause_id, c.page) for c in truth.clauses
    ]
    assert [c.text for c in got.clauses] == [squash(c.text) for c in truth.clauses]
    s = summary(score(truth, got, {}))
    assert all(ok == n for ok, n in s["overall"].values()), s["overall"]


def test_the_request_uses_structured_output_and_effort(seeds):
    _, client = run("c_01", oracle("c_01", seeds))
    (kw,) = client.requests
    assert kw["model"] == "claude-opus-5-5" and "thinking" not in kw and "temperature" not in kw
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert kw["output_config"]["effort"] in ("low", "medium", "high", "xhigh", "max")
    assert "anyOf" not in json.dumps(kw["output_config"]["format"]["schema"]), "no unions"


def test_a_paraphrased_quote_is_sent_back_once_and_the_fix_kept(seeds):
    good = oracle("c_01", seeds)
    bad = with_term(good, "rent_eur", quote="La renta es de 1.150 euros al mes")
    result, client = run("c_01", bad, good)
    assert set(result.rejected) == {"rent_eur"} and not result.fallback
    assert "rent_eur" in client.requests[1]["messages"][-1]["content"]
    assert result.contract.term("rent_eur").value == 1150


def test_a_quote_still_wrong_after_the_retry_is_stored_as_ambiguous(seeds):
    bad = with_term(oracle("c_01", seeds), "rent_eur", quote="mil euros")
    result, _ = run("c_01", bad, bad)
    term = result.contract.term("rent_eur")
    assert result.fallback.keys() == {"rent_eur"}
    assert term.status == "ambiguous" and term.value is None
    clause = next(c for c in result.contract.clauses if c.id == term.clause_id)
    assert term.clause_id == TRUTHS["c_01"].term("rent_eur").clause_id and term.quote == clause.text


def test_values_are_checked_against_the_domain_model(seeds):
    bad = with_term(oracle("c_01", seeds), "payment_day", value="40")
    result, _ = run("c_01", bad, bad)
    assert "payment_day" in result.rejected and result.contract.term("payment_day").value is None
    stated_without_value = with_term(oracle("c_01", seeds), "rent_eur", value="")
    result, _ = run("c_01", stated_without_value, stated_without_value)
    assert "no value" in result.rejected["rent_eur"]
    pets = with_term(oracle("c_01", seeds), "pets", value='{"policy": "sometimes"}')
    result, _ = run("c_01", pets, pets)
    assert "pets" in result.fallback


def test_a_clause_that_cannot_be_found_is_retried_then_fails(seeds):
    data = json.loads(oracle("c_01", seeds).model_dump_json())
    data["clauses"][2]["heading"] = "CLÁUSULA INVENTADA"
    bad = ExtractionOut.model_validate(data)
    result, _ = run("c_01", bad, oracle("c_01", seeds))
    assert any(k.startswith("clause") for k in result.rejected) and not result.fallback
    with pytest.raises(ExtractionError, match="heading"):
        run("c_01", bad, bad)


def test_an_upload_keeps_the_clauses_it_can_find(seeds):
    """D37: an upload leaves out a clause it cannot find instead of failing; a term on that
    clause is not trusted, and the other clauses keep their ids and terms."""
    data = json.loads(oracle("c_01", seeds).model_dump_json())
    lost = data["clauses"][2]
    lost["heading"] = "CLÁUSULA INVENTADA"
    bad = ExtractionOut.model_validate(data)
    result, _ = run("c_01", bad, bad, partial=True)
    assert list(result.dropped) == [f"clause {lost['number']}"]
    truth = TRUTHS["c_01"]
    kept = {c.number: c.text for c in result.contract.clauses}
    assert lost["number"] not in kept and len(kept) == len(truth.clauses) - 1
    assert all(kept[c.number] == squash(c.text) for c in truth.clauses if c.number in kept)
    on_lost = {t.field for t in truth.terms if t.clause_id and truth.clauses[2].id == t.clause_id}
    assert on_lost and on_lost <= set(result.fallback)  # its terms are not trusted
    for t in result.contract.terms:  # every quote still verbatim in its own clause (rule 5)
        if t.clause_id:
            clause = next(c for c in result.contract.clauses if c.id == t.clause_id)
            assert t.quote in clause.text


def test_an_upload_with_no_clause_found_still_fails(seeds):
    data = json.loads(oracle("c_01", seeds).model_dump_json())
    for c in data["clauses"]:
        c["heading"] = "NADA " + c["heading"]
    bad = ExtractionOut.model_validate(data)
    with pytest.raises(ExtractionError):
        run("c_01", bad, bad, partial=True)


def test_an_annex_points_at_the_clause_it_replaces(seeds):
    cid = next(c for c, t in TRUTHS.items() if any(k.supersedes_clause_id for k in t.clauses))
    result, _ = run(cid, oracle(cid, seeds))
    annex = next(c for c in result.contract.clauses if c.supersedes_clause_id)
    assert annex.id == f"{cid}_a1"


# ---------------------------------------------------------------- scoring


def test_scores_per_field_and_variant(seeds):
    truth = TRUTHS["c_01"]
    wrong = truth.model_copy(
        update={"terms": [
            t.model_copy(update={"value": 999}) if t.field == "rent_eur" else t
            for t in truth.terms
        ]}
    )  # fmt: skip
    rows = score(truth, wrong, {"rent_eur": "rent/a"})
    s = summary(rows)
    assert s["per_field"]["rent_eur"]["value_accuracy"] == (0, 1)
    assert s["per_variant"]["rent/a"]["value_accuracy"] == (0, 1)
    assert s["overall"]["status_accuracy"] == (len(FIELDS), len(FIELDS))
    missing = summary(score(truth, None, {}))
    assert missing["overall"]["status_accuracy"] == (0, len(FIELDS))
    assert not missing["gates"]["status_accuracy"]


def test_ambiguity_recall_counts_only_ambiguous_fields():
    cid = next(c for c, t in TRUTHS.items() if any(x.status == "ambiguous" for x in t.terms))
    truth = TRUTHS[cid]
    s = summary(score(truth, truth, {}))
    ok, n = s["overall"]["ambiguity_recall"]
    assert n == sum(t.status == "ambiguous" for t in truth.terms) and ok == n


# ---------------------------------------------------------------- CONTRACT_SOURCE


def test_extracted_contracts_load_and_are_marked(conn, ref, monkeypatch, tmp_path):
    monkeypatch.setattr(seed_module, "EXTRACTED_OUT", tmp_path)
    monkeypatch.setenv("CONTRACT_SOURCE", "extracted")
    with pytest.raises(FileNotFoundError, match="make extract"):
        load_contracts()
    for c in TRUTHS.values():
        (tmp_path / f"{c.id}.json").write_text(c.model_dump_json(), encoding="utf-8")
    contracts = load_contracts()
    assert all(isinstance(c, ResolvedContract) for c in contracts) and len(contracts) == 16
    try:
        seed(conn, ref, contracts, reset=True)
        sources = {r[0] for r in conn.execute("SELECT DISTINCT source FROM contracts")}
        assert sources == {"extracted"}
    finally:
        monkeypatch.delenv("CONTRACT_SOURCE")
        seed(conn, ref, load_contracts(), reset=True)
    with pytest.raises(ValueError, match="CONTRACT_SOURCE"):
        seed(conn, ref, contracts, reset=True, source="pdf")
