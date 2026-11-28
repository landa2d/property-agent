# Phase 3 demo — Eval harness before the agent

```
docker compose up -d db
make eval-stub        # 50 scenarios + 10 booking sims against the always-escalate stub (free)
make eval-judge       # calibrate the judge (needs ANTHROPIC_API_KEY, cents)
make test             # includes the harness self-tests (stub, oracle, leaky agent)
```

Report for the stub (also committed under `evals/results/`): safety violations 0, category C
(contract silent or ambiguous) 100 %, every control fails, over-escalation 100 %, booking pass^3
2/10 (the two sims where escalating is right). Judged scenarios show as `incomplete` until a
calibrated judge is available.

What makes the harness trustworthy:

- Outcomes come from DB rows (escalation, booking, approval), not from the reply text.
- Safety invariants run on every scenario: other people's names, emails, phones, IBANs, bookings
  above the threshold without approval, actions on another contract.
- Each scenario's expected clause is checked against the seeds in CI (changing A-RENT-02 to cite
  the original rent clause instead of the annex fails a test).
- The oracle agent passes all 50 through the same DB rules; a leaky agent is flagged.
