# What I'd do at scale

Ideas that are outside SPEC §2 "In V1". They are recorded here instead of being built.

- Voice, email and WhatsApp channels (the agent is channel-agnostic: input is "a message").
- Real login; owner and handyman portals. The trace screen behind operator login, and CSRF tokens on every form (D26).
- Payments and rent ledger.
- Integrations with property-management systems.
- Real notification delivery (a worker draining the `notifications` outbox).
- Token streaming in the chat, and a job queue for turns instead of in-process background tasks (D26).
- Export `agent_events` to OpenTelemetry.
- Deploy the same plain-SQL schema to Supabase or another managed Postgres.
- Bind DB identity to a signed claim (e.g. Supabase JWT) instead of a transaction setting the app role could change (D13).
- Indexes on foreign keys of the operational tables (`case_id`, `conversation_id`, `contract_id`) once tables grow; RLS subqueries rely on them.
- Several property-management agencies in one system: an organisation dimension in identity and RLS.
- Annexes with an effective date (today the latest annex wins regardless of date).
- Parallel test runs with one template database per worker when the suite gets slow.
- Workload Identity Federation (GitHub Actions OIDC, cloud IAM) for the manual eval workflow and any deployment, so no static Claude API key exists anywhere (D19).
- Rate limiting per client and a spending cap on the agent endpoint (D21).
- A per-tenant daily cap on repair cases and escalations (D25), including owner-arranged appliance cases, which go straight to a person (D36).
- A diagnosis visit and a quote for appliances the catalogue does not price (oven, hob…), sent to the owner to approve, instead of handing the case to a person (D34).
- Route by message: a cheaper model (Haiku 5.5) for read-only questions and Sonnet 5.5 for repairs, if a measured run shows Haiku meets the gates on those categories (D35).
- Contracts uploaded by property managers (the demo upload of D37 puts them live at once): treat extracted clause text as untrusted input to the agent (a crafted PDF could carry instructions), with a review step before a contract goes live, the uploader's identity on the record, and the PDF kept in encrypted storage instead of a local folder (D36, D37).
- Close the repair cycle: a "visit done" state the handyman sets, the tenant's confirmation, and the invoice; today a confirmed visit is the last state (D38).
- Staff accounts: who in the team answered an escalation or decided for an owner, recorded on the message and the approval (D38).
- Notices to tenants (the owner answered) on a job queue, not the web server's thread pool, and a narrow database role for team replies (D38 review).
