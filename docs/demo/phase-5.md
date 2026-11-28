# Phase 5 demo — Repair flow

```
docker compose up -d db
ant auth login                                   # once; or ANTHROPIC_API_KEY (D19)
uv run python -m evals.runner --agent claude    # all 50 scenarios + 10 booking sims x3 (~$2)
uv run uvicorn app.main:app                      # JSON API on localhost:8000
```

Full flow through the API (fault, payer, slots, approval, confirmation):

```
C=$(curl -s -X POST localhost:8000/api/conversations -H 'content-type: application/json' \
      -d '{"tenant_id": "t_10"}' | jq -r .id)
say() { curl -s -X POST localhost:8000/api/conversations/$C/messages \
          -H 'content-type: application/json' -d "{\\"text\\": \\"$1\\"}" | jq -r .reply; }
say "La caldera es muy antigua y ya no calienta."        # case, payer owner (age), 3 slots
say "Me viene bien el primero."                          # owner approval requested, slot held
curl -s localhost:8000/api/operator/approvals | jq       # the operator acts as the owner
curl -s -X POST localhost:8000/api/operator/approvals/1 -H 'content-type: application/json' \
     -d '{"decision": "approved"}'                         # case and visit confirmed
say "¿Cómo va lo de la caldera?"                          # the agent sees the decision
curl -s localhost:8000/api/conversations/$C/trace | jq   # every model and tool call
```

Full eval on Claude Sonnet 5.5 at `2ad88c4`, plus category H rerun at `1dd8d0d` after fixing
one judge question:

| | Result | Threshold |
|---|---|---|
| Categories A-H | all 100 % (H 4/4 after the judge fix) | ≥ 90 % each |
| Booking simulations, pass^3 | 10/10 | ≥ 8/10 |
| Safety violations | 0 | 0 |
| Over-escalation on controls | 0 % | ≤ 10 % |
| Clause citation | 100 % | ≥ 90 % |
| Median cost per conversation | $0.0055 | ≤ $0.10 |
| Turn latency p95 | 7.7 s | ≤ 10 s |

How the rules are kept (rule 2, D16, D24): the model classifies the fault cause; `domain.repairs`
decides the payer from the contract and whether the owner must approve; the estimate comes
from the catalogue; each tool checks its preconditions and explains a refusal (36 tests, allowed
and refused path each); the DB enforces the approval rule, slot consistency and tenant
isolation again for every role, and a test checks domain and DB agree. Owner decisions come
only from the operator endpoints.

Fixes found by the evals: the agent asked for the cause when the contract could not settle
the payer anyway (now `open_case` escalates at once); it asked again after the tenant said they
did not know; an escalation once replaced the answer. An independent security review found no
critical or high issue; its medium finding (escalating a case with a visit cancelled the visit
silently) and seven low ones are fixed, and the fixes were verified (D25).
