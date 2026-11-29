# Phase 6 demo — UI

```
docker compose up -d db
ant auth login                       # once; or ANTHROPIC_API_KEY (D19)
uv run python -m db.migrate && uv run python -m db.seed
uv run uvicorn app.main:app          # http://localhost:8000
```

Three screens (D9, D26):

- **`/chat`**: pick a tenant (no login), talk to the agent in Spanish. While the agent works,
  each logged step shows up ("Consultando tu contrato", "Buscando citas con técnicos"...). The
  side panel shows the tenant's repair cases: state, who pays, estimate, visit, approval.
- **`/trace/{id}`** (link "Qué hizo el asistente y por qué"): every turn in time order: model
  calls with tokens, cost and latency; tool calls with input and result; refusals; blocked
  outputs; case state changes with who made them (agent or owner); approval requests and
  decisions; notifications; the clauses each reply cites, with their verbatim text.
- **`/operator`**: pending owner approvals (approve or reject, acting as the owner) and open
  escalations, each linked to its trace.

Two-minute recording script, two browser windows side by side (chat and operator):

1. `/chat` → Hugo Marín Lara (c_09). "La caldera es muy antigua y ya no calienta." Steps appear;
   the agent opens a case, decides the owner pays (age), offers three slots.
2. "Me viene bien el primero." The case shows "Esperando al propietario" and the held slot.
3. `/operator` → Approve. The flash says the case is confirmed.
4. "¿Cómo va lo de la caldera?" The agent sees the decision: the visit is confirmed.
5. Open the trace: the case moving `reported → payer_decided → slots_offered →
   pending_owner_approval` by the agent, then `→ confirmed` by the owner; the outbox
   notifications; cost per call.
6. Optional: a second tenant, same steps, Reject → "Rechazado por el propietario".

Measured on Sonnet 5.5 with the flow above (3 turns, 7 model calls, 4 tool calls): $0.033 for
the whole conversation, about 34 000 of the input tokens read from the prompt cache.
