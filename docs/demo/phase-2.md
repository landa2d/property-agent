# Phase 2 demo — Schema, RLS, case machine

```
docker compose up -d db
make test                       # 362 tests; the RLS ones are in tests/test_rls.py
uv run pytest tests/test_rls.py -v -k "exactly_their_rows"
```

What the run shows, all with raw SQL as `agent_app` (the agent's role), no tool or prompt involved:

- **Tenant A cannot see tenant B's rows** in any of 15 tenant-scoped tables
  (`test_tenant_sees_exactly_their_rows`): what each tenant sees equals exactly what belongs to
  them, and other tenants' rows exist but stay hidden.
- **No identity, an unknown tenant or an injection attempt** (`t_01' OR '1'='1`) sees nothing.
- **Writes into another tenant's data are refused** by the policies (conversation, case, message,
  event, escalation, notification, slot offer, approval); updates to another tenant's case touch
  zero rows.
- **The agent role lacks privileges** to decide approvals, read the event log or outbox, read
  handyman phones, delete, truncate, or disable RLS.
- **Co-tenants** (c_03) share cases but not conversations, and cannot modify each other's case.

Case machine (`tests/test_case_machine.py`): every (from, to, actor) combination is checked against
the table; the DB copy equals the Python one; the trigger rejects disallowed transitions for every
role; the agent cannot confirm a pending approval even by writing SQL directly and forging
`app.actor`; every state change is logged with its actor; logs are append-only; no double booking.

Sanity check done while building: making the `bookings` policy `USING (true)` fails 5 tests.
