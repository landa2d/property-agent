# What I'd do at scale

Ideas that are outside SPEC §2 "In V1". They are recorded here instead of being built.

- Voice, email and WhatsApp channels (the agent is channel-agnostic: input is "a message").
- Real login; owner and handyman portals.
- Payments and rent ledger.
- Integrations with property-management systems.
- Real notification delivery (a worker draining the `notifications` outbox).
- Token streaming in the chat.
- Export `agent_events` to OpenTelemetry.
- Deploy the same plain-SQL schema to Supabase or another managed Postgres.
- Bind DB identity to a signed claim (e.g. Supabase JWT) instead of a transaction setting the app role could change (D13).
