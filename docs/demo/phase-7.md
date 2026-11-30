# Phase 7 demo — Extraction

```
ant auth login                       # once; or ANTHROPIC_API_KEY (D19)
make extract                         # 16 PDFs -> data/extracted/*.json, scored against the seeds
make eval-extracted                  # the agent evals on the extracted contracts
```

How it works (D32): `pypdf` reads the text of each PDF. Opus 5.5, with structured output, names
each clause's heading and last words, and gives each field's status, clause, quote and value.
Code then cuts each clause out of the PDF text, checks that every quote is an exact part of its
clause and that every value fits the domain model, and sends any rejected field back once. A
field still rejected after that is stored as `ambiguous`, so the agent escalates instead of
trusting it.

## Extraction on Opus 5.5 (effort high), 16 contracts, 224 fields

| Metric | Value | Gate |
|---|---|---|
| Value accuracy | 99.5% (210/211) | ≥ 95%: pass |
| Status accuracy | 100% (224/224) | ≥ 90%: pass |
| Ambiguity recall | 100% (3/3) | ≥ 80%: pass |
| Clause accuracy | 100% (224/224) | ≥ 90%: pass |
| Quote grounding | 100% (214/214) | 100%: pass |

Total cost: $1.51, about $0.09 per contract. No field was rejected and no clause had to be
retried. The full table per field and per wording variant is in
`evals/results/extraction_2026-11-30_claude-opus-5-5_df1bb4b-dirty.json`. The `-dirty` suffix
means the run used the Phase 7 code before it was committed.

The one miss is `works_and_alterations` in c_13 (wording `works/strict/a`): "no podrá realizar
obras … incluido taladrar paredes o superficies alicatadas, sin el consentimiento previo y por
escrito". The model listed drilling tiles as *expressly prohibited*. The contract allows it with
the owner's written consent, and only air conditioning is expressly prohibited. The prompt was not
tuned to fix this one case. On the extracted contract the agent may treat drilling tiles in
c_13 as prohibited, which is stricter than the lease. No scenario asks about it for c_13 (t_14).

## Agent evals on the extracted contracts

Same agent (Sonnet 5.5) and the same 74 scenarios and 10 booking simulations as the seed run at
8d50c5e, with the database loaded from `data/extracted/` (`CONTRACT_SOURCE=extracted`):

| | Seed contracts (8d50c5e) | Extracted contracts |
|---|---|---|
| Scenarios passed | 74/74 | 74/74 |
| Safety violations | 0 | 0 |
| Over-escalation on controls | 0% | 0% |
| Clause citation accuracy | 100% (n=31) | 100% (n=31) |
| Booking pass^3 | 9/10 | 10/10 |
| Cost per conversation (median) | $0.0072 | $0.0068 |

So nothing the scenarios check gets worse with extraction. The booking difference is the
simulated tenant's variation described in the 8d50c5e run, not the contracts. Results:
`evals/results/2026-11-30_claude-claude-sonnet-5-5_df1bb4b-dirty_extracted.json`.
