"""`python -m data.generator` (make data): render every seed to data/contracts/c_NN.{pdf,json}."""

from data.generator.render import render_pdf
from data.generator.resolve import load_library, resolve
from data.seeds import CONTRACTS_OUT, load_contract_seeds, load_reference


def main() -> None:
    ref, lib = load_reference(), load_library()
    CONTRACTS_OUT.mkdir(exist_ok=True)
    for seed in load_contract_seeds():
        pdf, contract = render_pdf(resolve(seed, ref, lib), ref)
        (CONTRACTS_OUT / f"{seed.id}.pdf").write_bytes(pdf)
        (CONTRACTS_OUT / f"{seed.id}.json").write_text(
            contract.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        print(f"{seed.id}: {len(contract.clauses)} clauses")


if __name__ == "__main__":
    main()
