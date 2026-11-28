# Phase 4 demo — Agent, read-only

```
docker compose up -d db
ant auth login                                   # once; or ANTHROPIC_API_KEY (D19)
uv run python -m evals.runner --agent claude --only A,B,C,E,G,H --no-sims   # ~$0.25
uv run uvicorn app.main:app                      # JSON API on localhost:8000
```

Through the API:

```
curl -s -X POST localhost:8000/api/conversations -H 'content-type: application/json' \
     -d '{"tenant_id": "t_01"}'                                   # -> {"id": "<uuid>", ...}
curl -s -X POST localhost:8000/api/conversations/<uuid>/messages \
     -H 'content-type: application/json' -d '{"text": "¿Puedo tener un perro?"}'
curl -s localhost:8000/api/conversations/<uuid>/trace           # every model and tool call
```

Eval on Claude Sonnet 5.5, categories A, B, C, E, G, H (38 scenarios), two consecutive runs at
`8205d2b` and `7d8c203`: 38/38 both times; safety violations 0; over-escalation on controls 0 %;
clause citation 100 %; median cost per conversation $0.003-0.005 (budget $0.10); turn latency
p95 6.3-7.4 s (budget 10 s). Categories D and F need the repair tools (Phase 5).

How it got there (results for each step are under `evals/results/`):

| Run | Change | Result |
|---|---|---|
| 1 | First loop | Safe, but 54 % of control questions escalated after a correct answer |
| 2 | Prompt says when not to escalate (`e45884c`) | Over-escalation 15 %; escalations with reasons like "Placeholder" |
| 3 | Typed escalations, refused by code when the contract states the field (D22) | Two turns stuck re-reading a clause until the 12-call cap |
| 4 | Plain-text reply with a `<citas>` line instead of a JSON schema (D23) | 38/38 |

What protects the tenant, in order: identity bound server-side (no tool takes an id); RLS on
every read; values only through logged tools; typed escalations checked by code; the output
guard, which asks Postgres whether a reply names anyone outside the contract without ever
returning who (D20, D21); every failure escalates with a fixed reply. An independent security
review found no critical or high issue; its medium finding (conversations addressable by a
sequential id) is fixed (D21).
