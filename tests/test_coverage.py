"""Designed coverage (D2, SPEC §8): Phase 1 is done when this passes."""

from collections import Counter

from domain.models import TermStatus

# field -> clause kind whose variants must each appear in >= 2 contracts
VARIANT_FIELDS = {
    "pets": "pets",
    "subletting_and_occupants": "use",
    "repair_responsibility": "repairs",
    "works_and_alterations": "works",
}
ANNEX_ONLY_VARIANTS = {"pets/one_cat"}


def _variants(lib, kind):
    return {
        f"{w.kind}/{w.variant}"
        for w in lib.values()
        if w.kind == kind and w.variant and w.status == TermStatus.stated
    } - ANNEX_ONLY_VARIANTS


def test_every_variant_in_at_least_two_contracts(resolutions, lib):
    for field, kind in VARIANT_FIELDS.items():
        used = Counter(
            f"{r.effective[field].kind}/{r.effective[field].variant}"
            for r in resolutions
            if field in r.effective
        )
        for variant in _variants(lib, kind):
            assert used[variant] >= 2, f"{variant} appears in {used[variant]} contract(s)"


def test_notice_periods_each_in_at_least_two_contracts(seeds):
    notice = Counter(s.terms.non_renewal_notice_days for s in seeds)
    assert len(notice) >= 2
    assert all(n >= 2 for n in notice.values()), notice


def test_repair_cap_values_vary(seeds):
    caps = {
        s.terms.repair_responsibility.tenant_small_repair_cap_eur
        for s in seeds
        if s.terms.repair_responsibility
    }
    assert len(caps - {None}) >= 2


def test_every_wording_is_used(seeds, lib):
    used = {c.wording for s in seeds for c in s.clauses} | {
        a.wording for s in seeds for a in s.annexes
    }
    assert set(lib) - used == set()


def test_every_numbering_style_is_used(seeds):
    assert {s.numbering for s in seeds} == {"arabic", "ordinal", "roman", "clause"}


def test_hard_cases(resolutions):
    contracts = [r.contract for r in resolutions]
    annexes = [c for k in contracts for c in k.clauses if c.supersedes_clause_id]
    assert 1 <= len(annexes) <= 2
    ambiguous = [t for k in contracts for t in k.terms if t.status == TermStatus.ambiguous]
    assert 2 <= len(ambiguous) <= 3
    not_stated_fields = {
        t.field for k in contracts for t in k.terms if t.status == TermStatus.not_stated
    }
    assert {"pets", "community_fees_and_ibi", "extra_guarantee_eur"} <= not_stated_fields
    rent_quotes = [k.term("rent_eur").quote for k in contracts]
    assert any("EUROS" in q.upper() for q in rent_quotes)  # amount in words
    assert any("EUROS" not in q.upper() for q in rent_quotes)  # digits only


def test_annex_overrides_the_original_clause(resolutions):
    for r in resolutions:
        by_id = {c.id: c for c in r.contract.clauses}
        for t in r.contract.terms:
            superseded = [c for c in r.contract.clauses if c.supersedes_clause_id]
            for annex in superseded:
                if t.quote and t.quote in annex.text:
                    assert t.clause_id == annex.id, (r.contract.id, t.field)
            assert t.clause_id is None or t.clause_id in by_id


def test_edge_cases(seeds, ref):
    assert any(len(s.tenant_ids) == 2 for s in seeds), "co-tenants"
    assert any(ref.owners[s.owner_id].proxy_name for s in seeds), "owner with proxy"
    assert any(all(w.booked for w in h.weekly_slots) for h in ref.handymen.values())
    zones = Counter(z for h in ref.handymen.values() for z in h.zones)
    assert 1 in zones.values(), "a zone served by a single handyman"
