# Phase 1 demo — Synthetic data

```
make data                       # seeds -> data/contracts/c_NN.pdf + c_NN.json (deterministic)
open data/contracts/c_06.pdf    # next to data/seeds/contracts/c_06.yaml
make test                       # coverage matrix, seed validation, reproducibility, DB loader
docker compose up               # migrates, loads 16 contracts, serves /health
```

Contracts are in Spanish (D12). What to look at:

| Contract | Hard case |
|---|---|
| c_03 | two co-tenants, jointly and severally liable; dates written in words |
| c_04 | owner represented by a proxy |
| c_06 | annex overrides "no pets" with "one cat only" (`pets.clause_id = c_06_a1`) |
| c_08 | annex raises the rent; payment day still cites the original clause |
| c_11, c_13, c_15 | deliberately ambiguous pets / repairs / works clauses (`status: ambiguous`) |
| c_12, c_14 | no pets clause / no expenses clause (`status: not_stated`) |

Reference data edge cases: handyman `h_04` is fully booked; `carabanchel` is served by a single
handyman (`h_02`).

Coverage (`tests/test_coverage.py`): every pets, use/subletting, repairs and works variant is
effective in at least two contracts; both notice periods appear at least twice; every wording
and every numbering style is used.
