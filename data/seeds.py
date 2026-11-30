"""Read and validate the YAML seeds in `data/seeds/`."""

from dataclasses import dataclass
from pathlib import Path

import yaml

from domain.models import (
    Calendar,
    ContractSeed,
    Handyman,
    Owner,
    Property,
    RepairCatalogItem,
    Tenant,
)

ROOT = Path(__file__).resolve().parent
SEEDS_DIR = ROOT / "seeds"
CONTRACTS_OUT = ROOT / "contracts"
EXTRACTED_OUT = ROOT / "extracted"  # written by `python -m extraction` (D32)


def _yaml(path: Path):
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass(frozen=True)
class Reference:
    owners: dict[str, Owner]
    tenants: dict[str, Tenant]
    properties: dict[str, Property]
    handymen: dict[str, Handyman]
    repair_catalog: dict[str, RepairCatalogItem]
    calendar: Calendar


def load_reference(seeds_dir: Path = SEEDS_DIR) -> Reference:
    def by_id(model, name, key="id"):
        items = [model.model_validate(x) for x in _yaml(seeds_dir / name)]
        out = {getattr(i, key): i for i in items}
        if len(out) != len(items):
            raise ValueError(f"duplicate {key} in {name}")
        return out

    return Reference(
        owners=by_id(Owner, "owners.yaml"),
        tenants=by_id(Tenant, "tenants.yaml"),
        properties=by_id(Property, "properties.yaml"),
        handymen=by_id(Handyman, "handymen.yaml"),
        repair_catalog=by_id(RepairCatalogItem, "repair_catalog.yaml", key="category"),
        calendar=Calendar.model_validate(_yaml(seeds_dir / "calendar.yaml")),
    )


def load_contract_seeds(seeds_dir: Path = SEEDS_DIR) -> list[ContractSeed]:
    seeds = []
    for path in sorted((seeds_dir / "contracts").glob("c_*.yaml")):
        seed = ContractSeed.model_validate(_yaml(path))
        if seed.id != path.stem:
            raise ValueError(f"{path.name}: id {seed.id!r} does not match file name")
        seeds.append(seed)
    return seeds
