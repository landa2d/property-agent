"""Seed schema validation and referential integrity."""

from collections import Counter


def test_contract_references_exist(seeds, ref):
    for s in seeds:
        assert s.property_id in ref.properties, s.id
        assert ref.properties[s.property_id].owner_id == s.owner_id, s.id
        assert all(t in ref.tenants for t in s.tenant_ids), s.id


def test_each_tenant_and_property_has_exactly_one_contract(seeds, ref):
    tenants = Counter(t for s in seeds for t in s.tenant_ids)
    assert set(tenants) == set(ref.tenants)
    assert all(n == 1 for n in tenants.values())
    assert sorted(s.property_id for s in seeds) == sorted(ref.properties)


def test_sixteen_contracts(seeds):
    assert len(seeds) == 16


def test_every_zone_has_a_handyman_for_every_catalogue_skill(ref):
    skills = {r.required_skill for r in ref.repair_catalog.values()}
    for zone in {p.zone for p in ref.properties.values()}:
        covered = {s for h in ref.handymen.values() if zone in h.zones for s in h.skills}
        assert skills <= covered, f"{zone} lacks {skills - covered}"


def test_contract_dates_are_consistent(seeds):
    for s in seeds:
        assert s.signed <= s.terms.start_date < s.terms.end_date, s.id
        assert all(a.signed > s.signed for a in s.annexes), s.id
