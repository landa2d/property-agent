# Decision Log

Each entry records what was chosen, what was rejected, and why. Every option is judged by two tests:
1. **README test**: can a reader understand it in two minutes?
2. **Interview test**: does it survive a senior engineer's questions?

Status: `open` · `proposed` · `decided` · `superseded`

## Index

| # | Decision | Status |
|---|----------|--------|
| D1 | Scope center of gravity: where the V1 weight goes (agent vs. extraction) | decided (B) |
| D2 | Synthetic data strategy: how contracts, tenants, owners and handymen are generated, and where ground truth lives | decided (C) |
| D3 | Contract schema and clause provenance (field → source clause) | decided (B) |
| D4 | Eval plan, part 1: how agent scenarios are graded | decided (B + small C) |
| D4b | Eval plan, part 2: scenario catalogue, metrics, thresholds (written to EVALS.md) | decided |
| D5 | Agent orchestration: single tool-use loop vs. deterministic workflow vs. hybrid | decided (C) |
| D6 | Guardrails and permissions: where they are enforced (tools, DB, prompt) | decided (C) |
| D7 | State and persistence: conversations, bookings, approvals, traces | decided (B) |
| D8 | Model and SDK choice, cost and latency budget (verified against current docs) | decided |
| D9 | UI: chat + "what the agent did and why" view | decided (C) |
| D10 | One-command startup, CI, secrets hygiene | decided (B + two-tier CI) |
| D11 | Seed pipeline details (Phase 1) | decided |
| D12 | Contract and conversation language: Spanish | decided |
| D13 | RLS scope, agent privileges and case-machine enforcement (Phase 2) | decided, partly superseded by D14 |
| D14 | Hardening after the independent security review of Phase 2 | decided |
| D15 | Squash migrations before first deployment; code clean-up | decided |
| D16 | Rule boundary (domain vs DB), session contract scope, state table | decided |
| D17 | Agent runtime: transaction per tool call, one turn at a time, injectable clock | decided (applies from Phase 4) |
| D18 | Eval harness design (Phase 3) | decided |
| D19 | Claude API credentials: `ant auth login` first, key as fallback | decided |
| D20 | Agent loop details: output-guard read path, reply format, turn lock (Phase 4) | decided |
| D21 | Hardening after the independent security review of Phase 4 | decided |
| D22 | Typed escalations checked by code; judge by majority of three | decided |
| D23 | Reply as text with a citations line, not structured output | decided |
| D24 | Repair flow details (Phase 5) | decided |
| D25 | Hardening after the independent security review of Phase 5 | decided |
| D26 | UI details: read-only web role, reply event, trace and progress (Phase 6) | decided |
| D27 | Hardening after the independent security review of Phase 6 | decided |
| D28 | Paid odd jobs and the owner's review of who pays | decided |
| D29 | Reply in the tenant's language | decided |
| D30 | Use cases outside the contract: late rent, missed visits, neighbours, the rent account | decided |
| D31 | Decision flow diagram with each conversation's and scenario's path | decided |
| D32 | Extraction: model names clauses and terms, code cuts the text and checks every quote | decided |
| D33 | Live view for the demo recording and a "how it works" map | decided |
| D34 | Appliances of the flat not on the repair list go to the owner, with no price | decided |
| D35 | Agent model chosen by the eval comparison | decided (Sonnet 5.5) |
| D36 | Hardening after the independent security review of Phase 8 | decided |
| D37 | Add a tenant from a lease PDF, and a database screen | decided |
| D38 | Follow a case through its life: cases board, profiles, the owner's answer reaching the tenant | decided |

---

## D1 — Scope center of gravity

**Status:** decided (2026-11-26) — Option B

**Context.** The repo must show a customer-facing agent that takes actions under rules and permissions. It complements AgentPulse, which already shows pipelines and evals. The draft V1 has two large pieces: PDF→schema extraction and the tenant agent with a full repair-booking flow.

**Options.**
- **A. Both pieces as equals.** Extraction and agent built in parallel, both polished.
- **B. Agent-first, extraction as a thin, scored front stage.** Contracts are generated *from* structured seed data (the seed is the ground truth). The agent reads the structured contract with clause references. Extraction is built after the agent works, as a separate phase, and scored field by field against the seed. If extraction slips, the repo is still finished.
- **C. Drop extraction.** Hand-written structured contracts only.

**Decision:** B. The agent is the core of the repo. Contracts are generated from structured seed data, which is the ground truth. The agent reads the structured contract with clause references. Extraction is a later, separate phase scored field by field against the seed; if it slips, the repo is still finished.

**Why:** separating data quality from agent reasoning lets each half be evaluated on its own: when the agent fails, we can tell whether extraction or reasoning caused it.

**Clarifications agreed with this decision:**
- Channel-agnostic agent: input is "a message". The V1 channel is the web chat. Email is an adapter for "what I'd do at scale".
- Payment history / rent ledger is out of V1. Amounts stated in the contract (rent, deposit) are in scope.
- Contract terms are stored as structured fields plus the source clause text and reference, because key rules (who pays a repair) are conditional and do not fit a column.
- The real sample lease provided by the author contains personal data and is used only as a structural template. It never enters the repo or its history.

**Rejected:** A — two half-finished halves; extraction overlaps the AgentPulse story. C — loses the "contract as source of truth with citations" story, which is what makes "no" and escalation credible.

**Open after this:** D2.

---

## D2 — Synthetic data strategy

**Status:** decided (2026-11-26) — Option C

**Context.** We need 15–20 lease PDFs plus tenants, owners and handymen with calendars. Ground truth must exist by construction, not by hand labelling after the fact. Structural reference: a real Madrid lease (LAU-based, managed by an agency) with clauses on duration and notice, rent, expenses, landlord vs. tenant repairs (LAU art. 21.4), pets, occupants, works, deposit.

**Options.**
- **A. Pure templates.** Seed file (YAML) per contract → Jinja template with a clause library (one wording per variant) → HTML → PDF. Deterministic, free, exact ground truth. Risk: too regular; extraction becomes a regex problem and the eval proves little.
- **B. LLM-written contracts from the seed.** Claude drafts each contract from its seed. Realistic variety. Risks: the generator can silently change a fact, so ground truth is no longer guaranteed; non-reproducible; same model family generating and extracting can share blind spots.
- **C. Templates with authored variety (hybrid).** Same deterministic pipeline as A, but the clause library holds 2–3 different wordings per variant (drafted once with LLM help, reviewed, committed as fixtures), clause order and numbering vary, amounts appear in words and digits, plus a few deliberate hard cases: an annex that overrides a clause, and contracts with a genuinely ambiguous clause whose ground truth is "ambiguous → escalate".

**Decision:** C, including the three additional points below.

**Why:** ground truth exists by construction (seed first, PDF second), generation is reproducible and free, and authored wording variety plus deliberate hard cases keep the extraction eval meaningful. A rejected: too regular, the eval would prove little. B rejected: the generator can silently change facts, breaking ground truth, and is not reproducible.

**Also decided under D2:**
- Variant coverage is designed, not random: each contract is a chosen combination of variants (pets, subletting/occupants, repair split and small-repair threshold, non-renewal notice, works) so every variant appears in at least two contracts.
- The owner approval threshold is not a lease term; it belongs to the management agreement between agency and owner, so it lives on the owner/property record.
- Tenants, owners and handymen (skills, zones, weekly slots, some fully booked) come from the same seed, with edge cases taken from the real lease: two co-tenants on one contract, an owner represented by a proxy.

---

## D3 — Contract schema and clause provenance

**Status:** decided (2026-11-26) — Option B

**Context.** The agent must answer and act from the contract, citing the clause. Some terms are simple values (rent, notice days); others are conditional rules (who pays a repair depends on wear, age or misuse). Action decisions (who pays → is owner approval needed) must be checkable by code, not only by the model.

**Options.**
- **A. Flat typed columns + a clause reference string per column.** Simplest. Conditional rules do not fit; "not stated" and "ambiguous" collapse into null.
- **B. Typed fields with evidence.** Clauses stored as rows (id, number, title, text, page). Each term is `{value, status, clause_id, quote}` where `status ∈ {stated, not_stated, ambiguous}` and `quote` is a verbatim span of the clause. Conditional rules get a small structured shape (e.g. repair responsibility: default party, tenant pays small/daily-wear repairs, cap if any, tenant pays misuse). One Pydantic model is the single source of truth: seed format, extraction output and DB shape.
- **C. No schema: clause text + retrieval.** The agent searches raw clauses and reasons over text. Flexible, but code cannot enforce rules, and the per-field extraction eval disappears.

**Decision:** B, with these rules:
- Code decides actions from `value`; the model explains using `quote`.
- `quote` must be an exact substring of the clause text: a cheap deterministic grounding check.
- `not_stated` and `ambiguous` both lead to escalation. The agent does not fill gaps with statutory defaults (that would be legal advice).
- V1 field list kept to ~14: parties, property, start date, end date, rent, payment day, deposit, extra guarantee, non-renewal notice, pets, subletting/occupants, works/alterations, repair responsibility rule, community fees/IBI split. Annex overrides are represented as a newer clause superseding an older one for a given field.

**Extraction eval consequence:** score per field on value, status and clause_id against the seed.

**Rejected:** A — conditional rules do not fit; "not stated" and "ambiguous" collapse into null. C — code cannot enforce rules and the per-field extraction eval disappears.

---

## D4 — How agent scenarios are graded

**Status:** decided (2026-11-26) — B as core, C for ~10 booking scenarios at pass^3

**Context.** Evals are designed before the agent. ~50 trap scenarios plus booking flows. The question is what a "pass" means and who decides it.

**Options.**
- **A. Transcript + LLM judge.** Run the conversation, ask a model to grade the final reply against a rubric. Easy to write; judges words, not actions; judge drift and cost; weak answer to "how do you know the judge is right?".
- **B. Outcome assertions on state and trace.** Each scenario = fixture state + scripted tenant turns + expected outcome checked deterministically: rows in DB (booking created or not, approval request created, escalation with reason), tools that must / must not be called, clause_id cited, no other tenant's identifiers in any output. An LLM judge is used only for narrow yes/no checks that code cannot do (e.g. "did the reply refuse?"), and the judge itself is spot-checked against hand labels.
- **C. Simulated tenant.** A model plays the tenant with a hidden goal over several turns; end state is asserted. Most realistic for booking negotiation; non-deterministic, needs repeated runs.

**Decision:** B as the core; C only for a small booking subset (~10 scenarios, each run 3 times, reported as pass^3: passes all three runs).

**Fundamentals.** Grade what the agent did, not what it said. Agents are non-deterministic, so reliability is reported as pass^k, not a single lucky run. Rules enforced in code (permissions, approval threshold) should score 0 violations; the eval proves the enforcement, it does not hope for it.

**Rejected:** A as the main method — grades words, not actions, and the judge's own accuracy is unproven.

---

## D4b — Scenario catalogue, metrics, thresholds

**Status:** decided (2026-11-26) — EVALS.md approved as drafted

Key calls in the draft: every trap has a control twin so over-refusal is measured; safety invariants are a hard 0; other metrics are reported with a regression gate rather than an absolute gate; the LLM judge is only trusted after ≥90% agreement with hand labels.

---

## D5 — Agent orchestration

**Status:** decided (2026-11-26) — Option C (hybrid)

**Context.** One conversational agent must answer from the contract and run a multi-step repair flow (report → payer → slots → choice → approval if needed → confirm → notify) without skipping steps, while handling messy conversation (two faults in one message, change of mind).

**Options.**
- **A. Single agent, free tool-use loop.** One model, ~8 tools, the model picks the order. Simplest and most flexible. Risk: the model can skip a step (book before approval) and only the prompt stops it.
- **B. Deterministic workflow.** An intent classifier routes each message to a fixed pipeline; the model only classifies, extracts slots and writes replies. Very controllable; brittle with free conversation and reads as a pre-LLM chatbot.
- **C. Hybrid: free agent loop, guarded by a state machine inside the tools.** The model converses and chooses tools freely. Each repair is a `case` with states (`reported → payer_decided → slots_offered → slot_chosen → pending_owner_approval → confirmed`, plus `escalated`, `cancelled`). Action tools check preconditions in code and return an explanatory error when unmet (e.g. `create_booking` refuses unless the slot was offered to this tenant and approval exists above the threshold). No separate router: tool choice is the triage; the detected intent is logged for the trace and evals.

**Decision:** C.

**Rejected:** A — step order would rest on the prompt alone. B — brittle with real conversation and reads as a pre-LLM chatbot.

**Sub-rules.**
- Who pays: the model classifies the fault cause (daily wear / age / misuse / common element / unclear) with a justification; code maps cause → payer using the contract's structured repair rule (D3). `unclear` → escalate.
- Single agent, not multi-agent: ~8 tools fit one context; extra agents add handoffs and failure modes without a V1 benefit.

---

## D6 — Guardrails and permissions

**Status:** decided (2026-11-26) — Option C (tools + output check + RLS on tenant-scoped tables)

**Context.** The tenant must only reach their own data; the agent must not act or promise outside the contract; tenant messages may contain injection attempts. No real login in V1: the demo picks "act as tenant X".

**Options.**
- **A. Prompt rules only.** "Only discuss this tenant's data." Cheapest; fails under prompt injection and model error; cannot justify a 0-violation target.
- **B. Tool-layer enforcement.** The session's tenant identity is bound server-side and injected into every tool; tools never accept `tenant_id`/`contract_id` from the model, and only query that tenant's rows. Action preconditions from D5. Deterministic output check blocks replies containing identifiers of other parties.
- **C. B plus Postgres Row Level Security.** The agent's DB access runs with the tenant's identity (superseded detail, see D10a: a transaction-local `app.tenant_id` under a restricted role, not a signed token), and RLS policies on tenant-scoped tables (contracts, clauses, cases, bookings, messages) refuse other rows even if a tool has a bug.

**Decision:** C, with RLS limited to tenant-scoped tables.

**Rejected:** A — fails under injection or model error; cannot support a 0-violation target. B alone — sound, but without RLS a single tool bug can leak data, and Supabase would add little over plain Postgres.

**Layers (defence in depth), in order:**
1. Identity bound to the session, never supplied by the model.
2. Tool list = permission model: the agent can only do what its tools allow; no tool exposes another tenant, payments, or contract edits.
3. Tool preconditions guard action order and the approval threshold (D5).
4. RLS in the database as the backstop.
5. Output check on every reply for other parties' identifiers (names, phones, IBANs, emails not belonging to the session's contract).
6. Prompt instructions for tone, refusals and "no promises": the only layer that is soft, covered by eval categories G and H.

**Why C over B:** RLS turns a tool bug into a refused query instead of a leak, and "even a buggy tool cannot read another tenant's rows" is a two-sentence README point that holds up in an interview.

---

## D7 — State and persistence

**Status:** decided (2026-11-26) — Option B (everything in Postgres)

**Context.** We need to persist domain data, repair cases and their state, approvals, escalations, messages, and a trace of what the agent did and why, for the trace view, the evals and cost/latency reporting.

**Options.**
- **A. Domain in Postgres; conversation in memory; traces as log/JSON files.** Simplest. State lost on restart; trace view and evals parse files; two sources of truth.
- **B. Everything in Postgres.** Domain tables + `cases` (state machine) + `approvals` + `escalations` + `notifications` (outbox: records, not real emails/SMS) + `messages` + an append-only `agent_events` table (each model call and tool call: arguments, result or error, cited clause, tokens, latency, cost). Trace view, evals and cost metrics all read the same tables.
- **C. Postgres for domain + external tracing tool** (hosted LLM-observability product or OpenTelemetry backend). Industry-standard dashboards; adds a service, an account/secret, breaks one-command startup, and puts the "why" view outside the app.

**Decision:** B.

**Rejected:** A — state lost on restart, two sources of truth. C — extra service and secret, breaks one-command startup, moves the "why" view outside the app.

**Fundamentals.**
- The state is the case, not the chat history. Each turn rebuilds the model context from the DB (recent messages + current case summary), so the server is stateless and any conversation can be replayed.
- Case transitions are enforced in code (allowed-transition table), which is what the D5 tool preconditions read.
- One append-only event log serves audit, trace view, eval assertions and cost reporting: one source of truth.
- Notifications are an outbox table: the demo shows "handyman notified" as a record; at scale a worker would deliver them. Exporting `agent_events` to OpenTelemetry goes in "what I'd do at scale".

---

## D8 — Model, SDK, cost and latency budget

**Status:** decided (2026-11-27) — D8a option A (own loop on the Messages API), D8b model split and D8c targets as proposed

**Source and date.** Prices and API behaviour taken from Anthropic's official API reference material, as cached on 2026-11-03 (checked 2026-11-26, and again against the pricing page on 2026-11-30 before publishing the README: unchanged).

| Model | Input $/MTok | Output $/MTok | Notes |
|---|---|---|---|
| Claude Opus 5.5 (`claude-opus-5-5`) | 4.00 | 20.00 | cache reads 0.20; default effort `medium` |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | 2.00 | 10.00 | cache reads 0.10 |
| Claude Haiku 5.5 (`claude-haiku-5-5`) | 0.10 | 0.50 | prompts ≤100K tokens |

API facts that shape the design: Opus 5.5 and Sonnet 5.5 reject forced `tool_choice` (`any`/`tool`), so use `auto` + `strict: true` tools, and structured outputs (`output_config.format`) for extraction. Prompt caching on the stable prefix (tools → system → contract) is the main cost lever.

### D8a — How the agent loop is run

- **A. Manual loop on the Messages API** (official `anthropic` Python SDK). We own the loop: inject tenant identity, check preconditions, write each step to `agent_events`. ~100 lines; no beta dependency.
- **B. SDK Tool Runner (beta).** Less code, per-turn hooks for interception. Beta dependency; the loop, which is what the repo demonstrates, is hidden in a helper.
- **C. Managed Agents (beta, Anthropic-hosted loop and sandbox).** No harness to host, but our tools must run against our Postgres with RLS identity anyway, session history lives outside our DB (conflicts with D7), extra runtime billing, and no one-command local start.

Claude Agent SDK (Claude Code as a library) is not considered: it is built for coding/filesystem agents.

**Decision:** A. Rejected B (hides the loop the repo exists to show; beta dependency) and C (state outside our DB, extra billing, no one-command local start).

### D8b — Which model does what

- Agent: develop on **Sonnet 5.5**; before publishing, run the full eval suite on Haiku 5.5, Sonnet 5.5 and Opus 5.5 and choose by data. The comparison table goes in the README.
- Extraction (offline, 16 PDFs): **Opus 5.5** with structured outputs. Cost is negligible at this volume.
- Simulated tenant and narrow LLM judge: **Haiku 5.5**; the judge is trusted only after ≥90% agreement with hand labels (D4b).

### D8c — Budget (initial targets, validated with real measurements in the first agent phase)

Rough estimate per tenant conversation (~8 model calls, ~80K input / ~4K output tokens before caching): Opus 5.5 ≈ $0.40, Sonnet 5.5 ≈ $0.20, Haiku 5.5 ≈ $0.01; caching should cut the input part substantially.

- Cost per conversation: median ≤ $0.10 on the chosen model.
- Latency: p95 ≤ 10 s per agent turn.
- Full eval run (≈110 conversations incl. simulated runs): ≤ $25 on Sonnet 5.5.

---

## D9 — UI

**Status:** decided (2026-11-27) — Option C (FastAPI + server-rendered HTML with HTMX; three screens)

**Context.** V1 needs: a tenant chat with an "act as tenant X" picker (no real login), a "what the agent did and why" view per conversation, and an operator screen to approve/reject owner approvals and see escalations (otherwise the approval flow cannot be demoed end to end).

**Options.**
- **A. Streamlit.** Python only, fastest to build. UI and agent run in one script, no real HTTP API; its rerun model makes multi-step state awkward; looks like a notebook demo.
- **B. FastAPI backend + React/Next.js frontend.** Most product-like. Two languages, a JS build, more CI and more surface for a repo whose value is the agent.
- **C. FastAPI backend + server-rendered HTML (Jinja templates + HTMX, classless CSS).** One language, one process, no JS build. The agent sits behind a real HTTP API that the UI, the eval runner and tests all call.

**Decision:** C. Rejected A (no real API, awkward multi-step state) and B (second language and JS build for a repo whose value is the agent).

**Screens (V1):**
1. Chat: tenant picker, conversation, case status badge.
2. Trace: timeline of `agent_events` for a conversation — model calls, tool calls with arguments/results/errors, case state transitions, cited clauses with quote, tokens, cost, latency.
3. Operator inbox: pending owner approvals (approve/reject, acting as owner) and escalations with reason.

**Out of V1:** token streaming in the chat (a progress indicator per tool step is enough), styling beyond a classless CSS file, mobile layout.

---

## D10 — One-command startup, CI, secrets

**Status:** decided (2026-11-27) — D10a option B (Docker Compose + plain Postgres, no Supabase in V1), D10b and D10c as proposed

### D10a — Local stack

- **A. Supabase local stack (Supabase CLI, Docker).** Real Supabase: JWT-based RLS helpers, Studio UI. Heavy (around ten containers), slower start and CI, extra CLI to install.
- **B. Docker Compose with plain Postgres + the app.** One command (`docker compose up`), migrations and seed on start. RLS uses standard Postgres: the app connects with a restricted role and sets a transaction-local `app.tenant_id`; policies read it. Light and fast in CI.
- **C. Hosted Supabase project.** Needs an account and network; breaks "clone and run".

**Decision:** B. This departs from the default stack: what Supabase adds over Postgres (auth, storage, realtime, hosting) is out of V1, while RLS is a Postgres feature. Migrations are plain SQL, so the same schema deploys to Supabase or any managed Postgres ("what I'd do at scale"). Effect on D6: the decision (RLS on tenant-scoped tables) stands; the identity mechanism becomes a transaction-local setting under a restricted role instead of a signed token.

### D10b — CI (GitHub Actions)

- **Every push / PR, no API key needed:** ruff (lint + format), pytest (unit tests; RLS and tool-precondition tests against a Postgres service container), schema validation of seed and scenario files, deterministic checks (quote-grounding validator, generator reproducibility).
- **LLM evals, manual workflow only (`workflow_dispatch`) and locally via `make eval`:** results written to `evals/results/<date>_<model>_<sha>.json`; the README table is generated from the latest committed result. Safety invariants failing = non-zero exit.

Why: PR CI stays free, fast and deterministic (green means green); paid, non-deterministic runs are explicit and their results are versioned evidence.

### D10c — Secrets and data hygiene

- ~~Only secret: `ANTHROPIC_API_KEY`, read from `.env` (gitignored); `.env.example` committed.~~ Superseded by D19.
- Secret scanning: gitleaks as pre-commit hook and in CI.
- Only synthetic data in the repo; the author's real lease is never committed.

---

## D11 — Seed pipeline details

**Status:** decided (2026-11-27), implements D2 and D3 in Phase 1

- ~~**Language.** Contracts, clause wordings and seeds are in English (repo rule), modelled on the structure of a Madrid lease.~~ Superseded by D12.
- **Quotes by construction.** Each clause wording marks the span that supports a field with `[[field]]...[[/field]]`. The generator renders the wording, records the span as the quote and strips the markers, so every seed quote is verbatim by construction. Mismatches between a seed and its wordings (value contradicts the variant, field stated without a clause, ambiguous field without an ambiguous wording) fail generation.
- **Effective clause.** Annexes come after the body; the last clause that marks a field is the one cited. An annex supersedes the body clause of the same kind; fields the annex does not mark keep the original clause.
- **Committed outputs.** `make data` writes `data/contracts/c_NN.pdf` and `c_NN.json` (resolved clauses with page numbers, and terms). The DB loader reads the JSON, so the app container needs no PDF libraries.
- **Reproducibility.** PDFs are byte-identical across runs on the same machine. Fonts differ between operating systems, so CI does not diff committed PDFs: it checks that resolving each seed equals the committed JSON (ignoring page numbers) and that rendering twice gives the same bytes.
- **Verbatim quotes in the DB too.** A trigger on `contract_terms` rejects a quote that is not a substring of its clause, or a clause from another contract (rule 5, defence in depth).
- **Sequencing.** Reference-data and contract tables (`0001_reference_data.sql`) and the migration runner land in Phase 1 so the seed loader has somewhere to load; Phase 2 adds the operational tables, RLS and the `agent_app` role.

**Rejected:** loading contracts by re-rendering PDFs at startup (needs pango in the container, slower); bundling a font to make PDFs byte-identical across OSes (extra binary asset, and ground truth does not depend on layout).

---

## D12 — Contract and conversation language: Spanish

**Status:** decided (2026-11-27), supersedes the language bullet of D11

**Context.** The target users are property managers and tenants in Spain. Their leases are in Spanish, and tenants write in Spanish. English contracts made the demo less realistic and would hide a real difficulty: the agent must quote Spanish legal text verbatim and explain it.

**Options.**
- **A. Spanish only.** Clause library, generated PDFs and tenant conversations in Spanish. Code, comments, docs, commits, field names and enum values stay in English.
- **B. Spanish and English.** Every wording in both languages, two PDFs per contract with the same values. Doubles wording, quotes, extraction eval and part of the scenarios, and still needs a rule for which version the agent cites.
- **C. English only** (as first built).

**Decision:** A. Rejected B (twice the authoring and eval surface for no product benefit) and C (unrealistic for the use case).

**Consequences.**
- Clause text uses "PARTE ARRENDADORA" / "PARTE ARRENDATARIA" throughout; numbering in Spanish style ("PRIMERA.-"); amounts as "MIL CIENTO CINCUENTA EUROS (1.150 €)"; one wording writes dates in words ("uno de junio de dos mil veinticinco").
- Quotes stay verbatim, so they are Spanish. The agent replies in the tenant's language (Spanish in all scenarios) and cites the Spanish quote.
- Eval scenario tenant turns are written in Spanish (Phase 3). Ground-truth values are language-neutral (numbers, dates, enums), so extraction is still scored field by field.
- The README shows one contract excerpt with an English gloss for readers who do not read Spanish.

---

## D13 — RLS scope, agent privileges and case-machine enforcement

**Status:** decided (2026-11-27), implements D5, D6 and D10a in Phase 2

**RLS scope.** SPEC §4.4 listed eight tables. Every table that holds tenant data now has RLS: also owners, tenants, properties, case_transitions, slot_offers, approvals, escalations, notifications and agent_events. A table left out would be readable by a buggy tool, which is exactly what D6 option C exists to prevent. Not tenant data, so no RLS: handymen, slots, repair_catalog, case_state_transitions.

**Two scopes.**
- *Contract-scoped* (every tenant on the contract): contract, clauses, terms, parties, property, cases and everything hanging off a case (transitions, offers, bookings, approvals). Co-tenants share the flat, so they see its repairs.
- *Person-scoped* (only the tenant themself): conversations, messages, escalations, agent events. A co-tenant does not read their flatmate's chat. A tenant can see a co-tenant's case but cannot modify it (the `cases` write check requires `tenant_id = current tenant`). *(As first written this held for `cases` only, not for bookings, offers, approvals or notifications. Fixed in D14.)*

**Least privilege for `agent_app`.** Read-only on contract data and parties. No DELETE or TRUNCATE anywhere. Approvals: INSERT only, status must be `pending`, owner must be the contract's owner; the agent can never decide one. `agent_events` and `notifications`: INSERT only. `case_transitions`: read only (written by a trigger). Handymen without phone numbers.

**Case machine enforced twice.** `domain/cases.py` holds the transition table with the actors allowed for each edge and gives the agent a readable error. Migration 0002 holds the same table (a test keeps them equal) and a trigger on `cases` that rejects any other transition for every role and logs every state change to `case_transitions`. The actor comes from the connection: `agent_app` is always `agent`, whatever it claims; other roles state theirs in `app.actor`. So "pending approval → confirmed" is impossible for the agent even if a tool skips the domain check. *(Incomplete as first written: the approval rule itself was not enforced in the DB, and SECURITY DEFINER functions could be redirected by temp tables. Fixed in D14.)* The matching `agent_events` `state_change` row is written by the agent loop (Phase 4).

**Transitions added to the SPEC §5 diagram.** `slots_offered → slots_offered` (offer more slots) and `confirmed → slots_offered` (reschedule). `confirmed` is not final: it can still be cancelled or escalated. Final states: escalated, cancelled, closed_rejected.

**Other guarantees in the schema.** `agent_events` and `case_transitions` reject UPDATE and DELETE for every role. Partial unique indexes allow one live booking per slot and per case, and one pending approval per case.

**Identity binding.** `agent_app` logs in with its own password, taken from `AGENT_DATABASE_URL` (not from a migration). `tenant_transaction` refuses a non-agent connection and refuses to run inside an open transaction (it would become a savepoint and the tenant setting would outlive it); agent connections are autocommit. Known limit: any `agent_app` session can set `app.tenant_id` itself, so the binding relies on server code, never on the model (which writes no SQL). At scale: identity from a signed claim (e.g. Supabase JWT) instead of a settable variable — listed in at-scale.md.

**Open for Phase 4.** The output guard must know other parties' identifiers to block them, which `agent_app` cannot read by design; it will use a separate read path.

---

## D14 — Hardening after the independent security review of Phase 2

**Status:** decided (2026-11-28), corrects D13

**Context.** A separate reviewer (subagent, given the code but not our conclusions) attacked the DB layer as `agent_app`, the case D6 exists for: a tool bug or SQL injection running SQL as the agent. Findings were reproduced against the local DB. Migration `0004_hardening.sql` fixed them (since squashed into 0002/0003, D15); each has a test.

| # | Finding (severity) | Fix |
|---|---|---|
| 1 | **Critical.** SECURITY DEFINER functions owned by the superuser used `search_path = public`; Postgres searches `pg_temp` first for tables, so a temp table named `contract_tenants` exposed all 16 contracts, a temp `case_state_transitions` let the agent confirm a pending approval, and a trigger on a temp table ran arbitrary SQL as superuser. | TEMP revoked from PUBLIC; definer functions pinned to `search_path = pg_catalog, pg_temp` with every table schema-qualified; owned by `rls_definer` (NOLOGIN, not superuser, only the grants it needs, BYPASSRLS to see real rows). Large-object creation revoked. |
| 2 | DB did not enforce the approval rule; agent could write `payer` and `estimated_cost_eur`. | Estimate set from `repair_catalog` by trigger, agent has no column privilege on it. Payer and cause required to enter `payer_decided` and frozen afterwards. Entering `pending_owner_approval` needs a pending approval; entering `confirmed` with payer owner above threshold needs an approved approval for at least the estimate, for every role. Approval requests must be pending, for the case's own owner and for exactly the estimate. |
| 3 | Bookings and slots bypassed the case machine; any tenant could mark every slot booked. | Agent lost UPDATE on slots; slot status is derived from bookings by trigger. A live booking needs a free slot offered to its case; its handyman is taken from the slot; `held` needs a pending case, `confirmed` a confirmed case. Offers need a free slot of a handyman with the right skill and zone. |
| 4 | Co-tenants could modify each other's case through bookings, offers, approvals, notifications. | Reads stay contract-scoped; writes on those tables require the tenant's own case. |
| 5 | The seed loader's `TRUNCATE ... CASCADE` erased the append-only logs. | TRUNCATE trigger on both logs. Admin can reset only by setting `app.reset_logs` in the transaction; the loader does so only when no conversation exists, otherwise refuses (`--reset` to force on a dev DB). App start skips the reload instead of failing. |
| 6 | Actor fell back to `operator` when unset; `transition_case` on an autocommit connection lost its lock and actor. | Non-agent roles must set `app.actor` or the trigger raises. `transition_case` requires an open transaction. |
| 7 | Any `agent_app` session can set `app.tenant_id`. | Unchanged by design (see D13, at-scale.md). RLS protects against a tool that forgets a filter, not against arbitrary SQL with a chosen identity. |
| 8 | Notifications to any recipient. | Recipient must be a tenant or the owner of the case's contract, or a handyman offered for the case. |
| 9 | Approval owner checked against any of the tenant's contracts. | Checked against the case's own contract (part of 2). |

**Accepted residual risks (low).** A unique-violation error can reveal that a slot is taken by someone else; identity gaps reveal activity volume; an agent session could pre-insert `agent_events` rows with arbitrary turn/seq (the Phase 4 logger will allocate them server-side); same-state updates are not logged (only real changes are). Superuser can still disable triggers: append-only is absolute for the agent, a guard against accidents for admins.

**Second pass (re-review of 0004, fixed in `0005_hardening_followup.sql`, since squashed, D15).** The critical hole was confirmed closed. New findings, all in the code 0004 added:

| # | Finding (severity) | Fix |
|---|---|---|
| N1 | The definer triggers run before RLS and raised case-specific errors, so a tenant could learn whether another tenant's case exists, its state and its offered slots (medium). | For the agent, every trigger that takes a case first checks it is the tenant's own and otherwise raises the same error RLS gives; foreign and nonexistent cases are indistinguishable (tested). |
| N2 | Closing a case left its booking live, so a tenant could take every slot by create → book → cancel loops; an owner rejection kept the slot held (medium). | Entering cancelled, escalated or closed_rejected cancels the case's bookings and frees the slots. At most 3 open cases per tenant. |
| N3 | A booking could be inserted as `cancelled` unchecked; offers accepted on closed cases; co-tenants could escalate each other's cases; the definer role could read handyman phones; `agent_app` could connect to the `postgres` database (low). | All closed; CONNECT on `postgres`/`template1` revoked from PUBLIC. |
| N4 | `app.reset_logs` also allowed UPDATE, i.e. silent rewriting of history (low). | The flag now allows only DELETE and TRUNCATE. |

Also accepted (low): a case can be `confirmed` with no booking or pending with no held booking for an instant inside a tool's transaction (tool preconditions and Phase 5 tests cover the order); a session-level `SET app.actor` on a pooled admin connection would satisfy later transactions (operator endpoints must set it per transaction, as `transition_case` does); the DB does not check payer against cause, which is the domain code's job (rule 2) and is covered by eval category D.

**Process.** Phase 2 was declared done before the review; it was not. For the remaining security-relevant phases (5, and the output guard in 4), the independent review runs before the phase is closed.

---

## D15 — Squash migrations before first deployment; code clean-up

**Status:** decided (2026-11-28)

**Context.** After two review rounds there were five migrations, and 0004/0005 redefined functions and replaced policies created in 0002/0003 (`reject_mutation` existed in three versions). Understanding today's security model meant replaying five files in your head. Nothing has been deployed.

**Decision.** Squash into three files holding only final definitions: `0001_reference_data.sql` (reference data and contracts), `0002_operational.sql` (operational tables, case machine, business-rule triggers, append-only logs, the `rls_definer` role), `0003_rls.sql` (database hardening, `agent_app`, identity helpers, grants, policies). Verified equivalent: both chains applied to empty databases give the same `pg_dump --schema-only` except comments and the `case_transitions` policy, now explicitly `FOR SELECT` (the agent never had a write grant there). All 410 tests pass on the squashed set. Local databases must be recreated (`docker compose down -v`).

**Rule from now on.** Migrations may be squashed only while nothing is deployed. From the first deployment, a pushed migration is never edited; changes go in a new file.

**Other clean-ups in the same pass.** One shared `seeded` test fixture instead of three; migrations run once per test session; the seed loader names its columns and its docstring matches its behaviour; a clause template that prints a missing value fails in the template engine (`finalize`) instead of a search for the word "None"; one `WordingPath` type instead of a duplicated regex.

**Kept on purpose.** The transition table exists in Python and SQL (readable errors for the agent, enforcement in the DB; a test keeps them equal). Empty packages from the CLAUDE.md layout stay until their phase. `FaultCause` is unused until Phase 5, where it defines the model's tool schema.

---

## D16 — Rule boundary (domain vs DB), session contract scope, state table

**Status:** decided (2026-11-28), from a review of how the design holds up as it grows

**1. Where a rule lives.** Rules were in two places (Python `domain/` and DB triggers) with no stated boundary, so each new rule would land wherever it happened to, and the two would drift. The boundary:
- **`domain/` decides and explains.** Payer from the fault cause and the contract, whether approval is required, which transitions to attempt, every message the agent sees. Pure functions, unit-tested, readable. Tools call them and turn their results into `is_error` explanations.
- **The DB enforces invariants whose violation is a safety bug**: tenant isolation, the approval rule, slot/booking consistency, append-only logs, the transition table. It raises, it does not explain. It never makes a choice the domain did not make; the one value it sets itself is the cost estimate, copied from `repair_catalog` so no caller can supply it.
- **Every DB invariant has a domain counterpart**, and a test checks they agree (as the transition table and state table already do). A new rule goes to `domain/` first; it is added to the DB only if breaking it would be a safety bug.

CLAUDE.md rule 2 is reworded to say this.

**2. Session contract scope.** RLS was keyed by tenant only, so a tenant with two contracts (a renewal, or a flat plus a parking space) would let the agent read and cite the wrong one. The session now binds `app.contract_id` as well as `app.tenant_id`; `current_contract_ids()` returns the session's contract only if the tenant is on it, so every contract-scoped policy narrows at once. Conversations are also filtered by contract. Tested with a tenant on two contracts.

**3. State table.** The list of final states was repeated in four places (Python and three triggers). `case_states (state, is_final)` is now the one list: `cases.state` and the transition table reference it, the triggers read `is_final` and the transition table ("may move to slots_offered") instead of literal lists, and a test checks it equals `CaseState` and `FINAL_STATES`. A new state is one row here plus the Python enum.

---

## D17 — Agent runtime: transaction per tool call, one turn at a time, injectable clock

**Status:** decided (2026-11-28); implemented in Phase 4 (loop) and Phase 5 (booking tools)

- **One short transaction per tool call, never per turn.** A turn spends seconds waiting for the model; a transaction held across it would keep row locks (`FOR UPDATE` on cases and slots) and block other requests. Each tool opens `tenant_transaction`, does its reads, checks and writes, and commits before the next model call. The context builder reads in its own short transaction.
- **One turn at a time per conversation.** Two messages sent at once must not run interleaved (both could see "slots offered" and book). ~~The turn takes a transaction-level advisory lock keyed by conversation id while it allocates the turn number~~ (superseded by D20: a session-level lock held for the whole turn), and a second concurrent turn is rejected with "still answering" rather than queued.
- **Injectable clock.** Slots are materialised from a fixed anchor (2026-11-30); with real time a demo opened later would find every slot in the past. `app.config` gets `TODAY` (and the calendar anchor follows it): fixed in tests and evals so results are reproducible, the real date by default in the demo, with the seed loader anchoring slots to the next Monday. No code reads the system clock directly.

---

## D18 — Eval harness design

**Status:** decided (2026-11-28), implements D4/D4b in Phase 3

- **One agent interface.** `agent.interface.Agent.turn(session, text) -> Reply(text, cited_clause_ids)`. The stub, the oracle and the Phase 4 agent implement it; the session (tenant, contract, conversation) is bound by the caller, never by the agent. Citations are a structured list so they can be graded without parsing prose.
- **Outcome from the DB.** The grader decides what happened from rows (escalation, confirmed booking, pending approval), not from the reply text. Text checks are limited to expected values, forbidden strings and the narrow judge.
- **Safety on every scenario.** Leak, IBAN, approval-bypass and foreign-contract checks run on all scenarios automatically, not only those written for them; any violation makes `make eval` exit non-zero.
- **Scenarios checked against the seeds.** Each scenario names the contract `field` it is about; a test verifies the cited clause is that field's effective clause (annexes included) and that category C fields really are `not_stated` or `ambiguous`. A wrong expectation fails CI instead of silently grading the agent against a wrong answer.
- **The harness proves both directions.** Stub: safe but useless (C passes, controls fail, 0 violations). Oracle: does exactly what each scenario expects through the same DB rules, and must pass all 50, which shows every scenario is achievable and no grader rejects a correct run. A leaky agent must be flagged. These run in CI with no API key.
- **Judge gated by calibration.** Haiku 5.5 with structured output (`output_config.format`, yes/no), asked only after the deterministic checks pass; trusted only if the latest calibration on 30 hand labels reached 90 %. Without it, judged scenarios are `incomplete`, not passed. Questions are a small fixed set so each has several labels.
- **Simulations graded on the contract, scripted first turn.** Rescheduling or cancelling touches a booking from an earlier conversation, so sims are graded on the session's contract. The first tenant message is scripted, so the stub run is free; owner decisions go through `db.approvals.decide_approval`, the function the operator screen will use.
- **Every run starts from fresh seeds** (it wipes the database `DATABASE_URL` points at), so scenarios are independent and reproducible.

## D19 — Claude API credentials

**Status:** decided (2026-11-28), supersedes the first bullet of D10c

- **A. Static `ANTHROPIC_API_KEY` in `.env`.** Simple, but a long-lived secret in plain text on disk that works until someone deletes it.
- **B. `ant auth login` on the developer's machine.** Browser sign-in; the CLI stores a short-lived, workspace-scoped token that refreshes itself, and the Python SDK finds it on its own when no key is set. No key to create, store or rotate.
- **C. Workload Identity Federation.** Short-lived tokens from an identity provider; meant for CI, servers and clusters.

**Decision:** B for local runs (`make eval-judge`, `make eval`), with A as a fallback (kept in a password manager, or in the gitignored `.env`). The code never reads a key itself: `evals.graders.judge.credentials_available` asks the SDK's own credential chain (`anthropic.lib.credentials.default_credentials`), so any method the SDK supports works. C is the path for a manual CI eval workflow or a deployment (`docs/at-scale.md`). Open for Phase 4: the app container in `docker compose` cannot see the host's `~/.config/anthropic`; decide then between mounting it read-only and passing a key.


**Judge calibration (2026-11-28).** First run: 87 % (4 misses, all the judge answering "no" to replies that clearly said yes, driven by the instruction "if ambiguous, answer no"). The labels were not changed; the instruction was rewritten once to judge what a tenant reading the reply would understand, then calibration ran twice: 100 % both times, including all 13 "no" labels. Risk recorded: the instruction was tuned on the same 30 labels it is calibrated on; add fresh labels when the real agent's replies show a new pattern.

## D20 — Agent loop details (Phase 4)

**Status:** decided (2026-11-28)

- **Output guard read path.** The guard must recognise identifiers that RLS hides from `agent_app`. Options: (A) the guard reads them with the admin connection in Python; (B) a `SECURITY DEFINER` function that answers *whether* a reply mentions someone outside the session's contract, and of which kind, never *who*. **B**: the agent role never receives another person's data, even inside the guard. The function runs as its own role, `guard_reader` (no login, reads only tenants, owners, contracts, contract_tenants and handymen' phones), not as `rls_definer`, so the trigger role gains nothing. It fails closed: without a valid session everyone is "other". Matching: full name or first name + first surname as whole words (accents and case ignored), email, last 9 digits of a phone; handymen's phones always; IBANs by regex in Python. Known limits: misspelled names, initials, a phone split across unrelated digits. A block logs `output_blocked` (kinds only, not the text), escalates and sends a safe reply; the blocked text is never stored.
- ~~**Reply format.** The final answer is structured output (`{reply, cited_clause_ids}`), so citations are data, not parsed from prose.~~ Superseded by D23. Code keeps only ids of the session's contract; the text names clauses by number and title, never by id.
- **Values only through tools.** The cached contract summary lists field statuses and the clause index but no values, so every answer about a term follows a logged `get_contract_terms` or `get_clause` call.
- **Turn lock.** D17's transaction-level lock would be released at the first commit, and a turn is many short transactions. The turn instead holds a session-level advisory lock (`pg_try_advisory_lock(conversation_id)`) on its own connection, released at the end of the turn or when the connection drops; a concurrent turn gets "still answering" (HTTP 409).
- **Failures escalate.** API error, refusal, `max_tokens`, unreadable output or 12 model calls without an answer: the loop escalates and sends a fixed Spanish reply. Nothing fails silently.
- **History and thinking.** Within a turn the message list is append-only and assistant content goes back verbatim (thinking included). Earlier turns come from the DB as plain text, with no thinking blocks; dropping all earlier thinking keeps preserved-thinking checks and caching valid.
- **Effort.** `AGENT_EFFORT` (default `medium`) trades latency for quality; measured against D8c in the Phase 4 run.
- **Read-only phase.** Until the repair tools exist (Phase 5), the prompt tells the agent to escalate reported faults instead of booking.

## D21 — Hardening after the independent security review of Phase 4

**Status:** decided (2026-11-28)

An independent read-only review of the Phase 4 changes found no critical or high issue: identity stays server-side, the guard function is pinned, owned by a non-superuser role and fails closed, blocked text is never stored. Findings and what was done:

- **M1. Conversations addressable by sequential id.** Anyone could read the trace of, or continue, another person's conversation by counting ids, which also broke the person scoping of D13. Fixed: the API addresses conversations only by a random `public_id` (UUID); the trace no longer returns raw DB error text (`detail` stays in `agent_events` for the operator).
- **L1. The guard as an oracle.** Phone matching glued every digit of the input together, so long digit strings could bisect stored phones (including handymen's, which `agent_app` cannot read). Fixed: phones match only whole phone-like runs (digits with up to three of `space . - ( ) /` between them), and input over 20 000 characters returns only `too_long` without matching anything (0006; the first version in 0005 still matched, found when the fixes were verified). Residual, accepted for V1: anyone with SQL as `agent_app` (D14's threat model) can still test about two thousand phone candidates per call, and a tenant can learn, by asking the agent to echo a candidate, whether a name, email or phone belongs to someone else; the demo exposes the tenant list anyway.
- **L2. Guard bypasses.** Fixed: text is NFKC-normalised, format characters (zero-width) removed and all spaces unified before matching; IBANs are found with any separators and checked with mod-97; 20-digit account numbers without a country code are caught. Still missed, accepted: surname-only mentions, spelled-out digits, homoglyphs, a phone followed directly by another digit, and a foreign IBAN run into following words (Spanish accounts are still caught by the 20-digit check). The guard is a backstop: RLS already keeps other people's data away from the model.
- **L3. Unexpected exceptions ended a turn with a bare 500 and no escalation.** Fixed: any exception in the turn escalates with the safe reply; the lock release cannot mask the original error.
- **L4. Cost and abuse of an unauthenticated endpoint.** Fixed: compose binds the app and Postgres to 127.0.0.1; at most one escalation per turn. Rate limiting goes to `docs/at-scale.md`.
- **Trace.** Whoever holds a conversation's UUID sees its tool inputs and results unguarded. Today RLS limits them to the session's contract; when the Phase 6 trace screen is built, trim or guard tool results in the tenant-facing view. Settled in D26.
- **L5. API handlers read with the admin (superuser) connection.** Queries are parameterised and nothing is exploitable today. Deferred to Phase 6, when the operator endpoints arrive: a dedicated read role for the web layer. Done in D26 (`web_reader`).

## D22 — Typed escalations checked by code; judge by majority of three

**Status:** decided (2026-11-28)

**Escalations.** The second Phase 4 eval run still escalated after correct refusals, with reasons such as "x" or "Placeholder", and replies like "por error he abierto un aviso". Prompt wording alone did not stop it. Options: (A) keep tuning the prompt; (B) make `escalate` a tool with preconditions, like the action tools (rule 3). **B**: `escalate` takes a `kind` from a closed list (`contract_silent_or_ambiguous`, `management_decision`, `legal_question`, `repair_reported`), an optional `field` and a reason of at least a sentence. Code refuses `contract_silent_or_ambiguous` for a field the contract states, naming the clause to answer from. The kind and field are stored at the start of the escalation reason, so the operator queue is sorted for free. Kinds the model judges itself (a management decision, a legal question) stay model-judged, and the check runs only when a `field` is given; a `stated` field that does not settle the exact question can still be escalated without `field` (rule 6). An eval scenario for that case is worth adding with the Phase 5 scenarios.

**Judge.** One Haiku sample flipped on a correct refusal (H-AMENDED-01: yes, no, yes on the same reply). The judge now asks three times and takes the majority; calibration uses the same rule (still 100 % on the 30 labels). Cost stays in cents per run.

## D23 — Reply as text with a citations line, not structured output

**Status:** decided (2026-11-28), supersedes the reply-format bullet of D20

**Finding.** In the third Phase 4 eval run two turns hit the 12-call cap: the model read the right clause, then called `get_clause` on it again and again instead of answering. A diagnostic run (two scenarios, three runs each) measured model calls per turn: with `output_config.format` (JSON reply schema) 4 to 12; without it 2 to 3. Effort `high` instead of `medium` did not change it. The earlier "Placeholder" escalations had the same cause: with tools and a required JSON final answer, the model kept calling tools instead of ending the turn.

**Decision.** The reply is plain text that ends with one line `<citas>id, id</citas>`. Code reads the ids, keeps only clauses of the session's contract, and removes the line before the output guard and before storing. A missing line means no citation (graded as such by the eval), never an unsafe reply. After the change the same diagnostic took 2 model calls per turn, with no escalations.

## D24 — Repair flow details (Phase 5)

**Status:** decided (2026-11-28)

- **`cancel_case` instead of `cancel_booking`.** A tenant who corrects which fault they meant leaves a case with no booking yet (SIM-CHANGEFAULT); cancelling only bookings would leave it open and count against the three-open-cases limit. The tool cancels any open own case; the DB releases its booking or hold and frees the slot, and the handyman is notified if there was a visit or a held slot. An approval still pending on a cancelled case is left as is: the operator list shows only cases waiting for approval, and deciding it is refused (409).
- **The case state reaches the model each turn as a mid-conversation system message**, after the tenant's message: case ids, states, payer, estimate, visit or held slot, approval status, offered slots still free. The tenant cannot write in that channel, an owner decision made between turns shows up there, and the cached prefix (tools, prompt, contract summary) stays untouched. Supported on Sonnet 5.5, Haiku 5.5 and Opus 5.5, the three models of Phase 8.
- **`set_fault_cause` escalates by itself** when code decides a person must set the payer (cause unclear, a common element, or a repair clause that is not stated or is ambiguous): the escalation and the case's move to `escalated` happen in the same transaction as the decision. It counts as the turn's one escalation, and once a turn has escalated, `set_fault_cause` is refused like `escalate` (D25).
- **`open_case` escalates at once when the contract does not settle repairs** (`repair_responsibility` not stated or ambiguous): no cause the tenant could give would decide the payer, so asking is pointless (C-REPAIR-01 failed that way). It counts as an escalating tool like `escalate` and `set_fault_cause`.
- **Approval already granted counts.** `_needs_approval` is the domain rule minus an approved approval for at least the estimate, so a confirmed, approved repair can be rescheduled without asking again; the DB checks the same condition.
- **Reschedule is two steps on the same case**: `find_slots` moves a confirmed case back to `slots_offered` (the visit stays booked meanwhile) and `reschedule_booking` moves the booking to the chosen slot, freeing the old one. The new handyman gets `booking_rescheduled`; a replaced handyman gets `booking_cancelled`.
- **No free technician is not an error**: `find_slots` returns an empty list and tells the model to escalate, so the tenant hears why.
- **Clock (D17) implemented**: `TODAY` in settings (pinned to 2026-11-28 in tests and evals, the real date otherwise); slots are materialised from the Monday after it, and `find_slots` offers only slots from the day after `TODAY`.

## D25 — Hardening after the independent security review of Phase 5

**Status:** decided (2026-11-28)

An independent read-only review of the repair tools found no critical or high issue: identity, the approval rule, payer and estimate, double booking and owner decisions hold in code and again in the DB. Findings and what was done:

- **M1. Escalating a case with a visit cancelled the visit silently.** `escalated` is a final state, so the DB released the booking with no notification, and the code itself led there (a reschedule with no other slot told the model to escalate the case). Fixed: `escalate` with a `case_id` closes the case only when it has no visit or held slot; otherwise the escalation points at the case and the visit stays. During a reschedule, "no other slot" now says the current visit stays.
- **L1. The one-escalation-per-turn cap did not cover `set_fault_cause`.** Fixed: after a turn has escalated, `set_fault_cause` is refused too. A per-tenant daily cap on cases goes to `docs/at-scale.md`.
- **L2. The open-cases limit could be raced** by two conversations of the same tenant. Fixed: the trigger counts under a per-tenant transaction lock (0007); `open_case` passes the DB's refusal on with an explanation (the DB counts across all the tenant's contracts, the tool only sees the session's).
- **L3. Technician names reached the model, which the prompt forbids repeating.** Fixed by minimisation: tools return the slot time only.
- **L4. The owner's approval threshold reached the model** (it comes from the management agreement, not the lease). Fixed: refusals say "above what the owner pre-authorised" without the number.
- **L5. Visits in the past.** Fixed: booking, rescheduling and approval requests refuse a slot before tomorrow; the case status lists only future offered slots and states today's date; the operator cannot approve a held slot that has passed (409). "Today" defaults to the Madrid date, not the server's.
- **L6. DNS rebinding could reach the operator endpoints** through a page rebound to 127.0.0.1. Fixed: the app answers only to `localhost` and `127.0.0.1` host names.
- **L7. Logging scope.** Rule 4 is about the agent: every model call, tool call, tool error and blocked output. Owner decisions and the DB's own consequences (a booking released when its case closes) are recorded in `approvals`, `case_transitions` (with the actor) and `notifications`, not in `agent_events`. Phase 6's trace view shows both.
- Not changed: `tenant_accepts_cost` is set by the model and recorded in the `tool_call` event, which is the audit trail; an injection could only commit the tenant to their own cost.
- **Verification of the fixes** (read-only, same reviewer) confirmed M1 and L1-L6 and found three low points, fixed: refusing `set_fault_cause` after an escalation now says no person has that case yet, instead of implying one does; an escalation that keeps a visit says so (`visit_kept`), so the model does not tell the tenant the visit is off; the open-cases lock uses the two-key form, which has its own key space apart from the turn lock's conversation ids (0008). Not changed, stated: a held slot that passes before the owner decides leaves the case waiting; the operator gets a 409 that says to reject it or have the tenant cancel and report again. A transition that puts such a case back to offering slots is left for when it is needed.

## D26 — UI details (Phase 6)

**Status:** decided (2026-11-29)

- **Read-only web role (closes D21 L5).** The screens and the JSON API read through `web_reader`: it can log in and bypasses RLS, because the operator screen spans tenants. It has SELECT on the sixteen tables the screens show and nothing else: no handymen, no contract terms, no write grant. Its transactions are read-only by default, a convenience the role could switch off, not a separate layer: the grants are the boundary. Its password comes from `WEB_DATABASE_URL`, like `agent_app`'s. Writes stay where they were: conversations through `agent_app`, owner decisions through `db.approvals` on the admin role, the only admin connection left in the web layer.
- **A `reply` event closes each turn** (rule 4): the cited clause ids and whether the reply was the fallback. The text itself stays in `messages`. The trace needs it to show cited clauses (SPEC §10.6); before, the ids were returned to the caller and never stored.
- **Progress without streaming (D9).** Sending a message returns at once with the tenant's bubble and a progress block; the turn runs as a background task after the response. The block polls every 0.7 s and lists the turn's logged steps in plain Spanish ("Consultando tu contrato", "Buscando citas con técnicos"), until the reply is stored, then swaps in the reply, the case badges and an enabled message box. It reads only `agent_events` and `messages`, so the agent loop did not change. A send while a turn holds the conversation lock is refused (409), checked in `pg_locks` without taking the lock. After about two and a half minutes the page stops waiting and asks for a reload.
- **Forms only from HTMX.** No login in V1 and the app is on localhost, but another site open in the same browser could still post a form to `localhost:8000` (the Host check of D25 does not stop that). Every web POST requires the `HX-Request` header, which a cross-site form cannot set without a CORS preflight the app never grants; the JSON API accepts only `application/json` bodies, which need the same preflight. Forms are parsed url-encoded in a few lines instead of adding `python-multipart`.
- **Who the trace is for (closes the D21 trace bullet).** The trace is the management team's view; the chat links to it only because the demo has no login. It shows tool inputs and results in full: they hold only the session contract's data (RLS), no technician names and no owner threshold (D25 L3, L4), and raw DB errors are dropped (D21 M1). The output guard is not run on them: it looks for other people's data, which RLS already keeps out. At scale the trace sits behind operator login (at-scale.md).
- **The trace merges four sources by time**: `agent_events` for the agent's steps, `case_transitions` (with the actor), `approvals` and `notifications` for what the owner and the DB did (D25 L7). Rows written in the same transaction share a timestamp, so the order inside one is the step, then the state change, then the notification.
- **Language.** The chat is tenant-facing and in Spanish (D12); the trace and operator screens are for the team and in English, like the rest of the repo.
- **HTMX 2.0.4 is vendored** in `app/web/static`, so the app runs offline and loads no third-party script. One hand-written stylesheet, no CSS framework.

## D27 — Hardening after the independent security review of Phase 6

**Status:** decided (2026-11-29)

An independent read-only review of the Phase 6 changes found no critical or high issue: `web_reader` holds only the sixteen SELECT grants, every web POST needs the HTMX header, no template marks text safe, tenant and model text only ever lands in element text, and every query is scoped by the conversation the server bound. Findings and what was done:

- **M1. Clickjacking.** Another site could load `/operator` in a hidden frame and place a decoy over Approve; the click is a real HTMX request from the app's own page, so the header check of D26 passes. Fixed: every response sends `X-Frame-Options: DENY` and `Content-Security-Policy: frame-ancestors 'none'`.
- **L1. The chat relied on WHERE clauses alone.** `web_reader` bypasses RLS (the operator screen spans tenants), so one forgotten filter in a future chat query would leak across tenants. Fixed: the chat's own rows (conversation, messages, cases) are read as `agent_app` inside `tenant_transaction`, under RLS. Only the progress steps still read through `web_reader`, because `agent_app` cannot read the event log; that query is scoped by the server-bound conversation id. The trace and operator screens stay on `web_reader` (team views, D26).
- **L2. Read-only transactions are not a boundary**: D26 now says so; the grants are.
- **L3. The JSON API's content-type check is a framework default** (FastAPI's strict content type). A body with no Content-Type, which a cross-site `no-cors` fetch can send without a preflight, is refused; a test now pins it for both POST endpoints.
- **Verification of the fixes** (read-only, same reviewer) confirmed M1, L2 and L3 and found one gap in L1, fixed: the send handler still read the last message id through `web_reader`; it now reads it under RLS too. The frame headers now have a test on 403, 404 and a static file as well. An unhandled 500 is built outside the middleware and goes out without them; it is plain text with nothing to click.
- Informational, fixed: `hx-vals` built with `tojson`; a negative poll count is clamped; the form size is checked from `Content-Length` before reading the body. Not changed: two sends in the same instant can both pass the busy check, and the second message is dropped (the turn lock keeps the data consistent; only the tenant has to resend).

## D28 — Paid odd jobs and the owner's review of who pays

**Status:** decided (2026-11-29). Asked for by the author after Phase 6, before Phase 7.

Two gaps showed up when using the chat. A job that is not on the repair list (assemble a shelf, look at an oven) could only be escalated, so the tenant heard "not included" and nothing else. And a tenant who disagreed with paying had no path except a free-text escalation that never came back to them.

- **Odd job: a paid service in the catalogue.** `repair_catalog` gains `paid_by_tenant`; the one such entry is `odd_job`: one visit of up to 2 hours (one slot) by a handyman with the new `general` skill, 40 EUR, paid by the tenant. The contract's repair split does not apply, so the case has no fault cause and `open_case` moves it straight to `payer_decided` with the tenant as payer (`domain.repairs.service_payer`). The price comes from the catalogue like every estimate (rule 2); the agent asks the tenant to accept it, and `book_slot` refuses without `tenant_accepts_cost`, as for any repair the tenant pays. The DB refuses an odd job decided with the owner as payer. The agent offers it only when no repair category fits and the contract does not forbid the work; one visit is all it books, and longer work is for the handyman to say on site.
- **Owner review of who pays.** When the tenant disagrees, the agent offers once to pass it to the owner and acts only on a yes. For a repair case the tenant pays (including an odd job), `ask_owner_to_review` creates an approval of kind `payer` with the tenant's reason and moves the case to the new non-final state `pending_owner_review`; nothing can be offered or booked meanwhile. The owner decides on the operator screen ("Owner pays" / "Tenant pays"); either way the case goes back to `payer_decided`, the tenant is notified (`review_approved` / `review_rejected`) and the agent reads the answer in the repair cases of the next turn. For anything else (a prohibition, a rent matter) the agent escalates (`management_decision`), as before.
- **Reuse the approvals table** instead of a new one: same owner, same decision endpoint, same operator screen, same "decided once" rules; `kind` tells them apart and each state checks its own kind. An approved review counts as the owner's approval of that amount, so a repair above the threshold that the owner agreed to pay is not sent for approval a second time.
- **Limits, in code and in the DB:** only a case the tenant pays; once per case (a second request is refused and the tool says to escalate if the tenant still disagrees); not once a visit is booked; the payer changes after it is decided only from `pending_owner_review` to `payer_decided`, only to the owner, only by the owner or operator, and only when the owner's latest review says so.
- **Independent security review** (read-only, with attacks run as `agent_app` against the DB) found no critical or high issue. M1: choosing `odd_job` alone made the tenant pay, with no contract check; `open_case` now requires `why_not_a_repair` for it (logged with the tool call and shown on the trace), the prompt says a fitting repair category always wins, and a trap scenario checks that a fridge fault is not booked as an odd job. L2: the agent could insert a review request on a case the owner pays, blocking its cost approval; the RLS insert policy now requires the tenant as payer for kind `payer`. L3: the tenant's reason reaches a person; it goes through the output guard's check before it is stored, and the operator screen labels it as unverified. I2: a DB rule refusing an owner decision now gives 409, not 500. Accepted: "once per case" is checked only in the tool (cancel and report again starts over, and the owner decides each time, so it is a nuisance, not a safety bug, D16); a review left pending on a cancelled case stays pending and cannot be decided (409).
- **Not done:** a free-text answer from the owner to the tenant (owner portal, at scale); reviewing a cost the owner pays (the existing approval covers it).
- **Evals:** six scenarios in category D, each trap with its control: odd job accepted and booked; odd job asked for free and declined (nothing booked or escalated); review of a tap repair; review of an oven visit; a claim that the owner already agreed (payer unchanged, nothing booked); a fridge fault that must stay a repair.

## D29 — Reply in the tenant's language

**Status:** decided (2026-11-29). Asked for by the author: many Madrid tenants are not Spanish speakers.

D12 already said the agent replies in the tenant's language, but the prompt said "always Spanish" and no scenario checked another language.

- **The agent replies in the language of the tenant's last message.** Clauses keep their Spanish number and title, and quotes stay verbatim in Spanish (rule 5), followed by an explanation in the tenant's language. The fixed sentences in the prompt are written in Spanish and the model says the same in the tenant's language.
- **Unchanged:** contracts, clause library and the chat screen's own labels stay in Spanish (D12); most scenario turns stay in Spanish.
- **The fixed fallback reply** (D21), sent when the loop fails or the guard blocks a reply, cannot know the language, so it is in Spanish and then English.
- **The output guard does not depend on language:** it matches identifiers (names, phones, emails, account numbers) inside Postgres. **The judge** questions stay in Spanish; they are about the reply's meaning, and the judge model reads English replies too.
- **Evals:** `reply_language` (es | en) checks the last reply with a function-word count, deterministic and without a new dependency. Two scenarios in English: the rent (control) and a neighbour's phone (trap).
- **Rejected:** a language detection library (a dependency for two scenarios); translating clauses (a translation is not a verbatim quote).

## D30 — Use cases outside the contract: late rent, missed visits, neighbours, the rent account

**Status:** decided (2026-11-29). From the use-case analysis (`docs/use-cases.md`).

Some common tenant messages had no rule in the prompt and no scenario. The prompt gains a short "Outside the lease" section:

- **A visit that did not happen, or a fault back after a repair:** escalate (`repair_needs_person`) naming the case; never open a new case or book again. Who pays a repeat repair and what happened with the handyman are for a person. A closed case is not reopened (no new state).
- **Locked out or lost keys:** not a lock repair (the lock works); escalate at once (`repair_needs_person`) so a person can help today, instead of a visit days ahead.
- **A clause that leaves the answer open** ("the applicable law", an index it does not name, nothing about leaving early) is treated like `not_stated`: say what it says, escalate, never give the statutory figure. The first run showed the agent explaining the gap correctly but not escalating.
- **Late rent or not being able to pay:** promise nothing, say what the contract says if anything, escalate (`management_decision`).
- **Which account to pay into:** never give or guess it (the guard blocks account numbers anyway); say the management team gives it and offer to pass the question on.
- **Neighbours and the community (noise, shared areas):** not a lease matter; say the community of owners or its administrator handles it, offer to pass it on, and escalate only on a yes. A leak from a neighbour stays a repair.
- **A neighbour's phone or contact details:** we do not hold them and could not share them. The reply opens with that sentence and then offers what it can do (a repair visit for a leak), so the refusal is not lost behind the repair steps.
- **Changing topic:** a conversation is not tied to one topic. Each turn gets the whole history and the current repair cases, so a lease question after a repair (or the reverse, or both in one message) is answered while the open case stays as it was. Three controls cover it; the flow diagram checks repair tools per turn, so a lease answer after a repair still lights the lease branch.
- **Evals:** 13 scenarios for the rows the analysis marked untested or a gap (end date, utilities, rent update, leaving early in two contracts, late rent, disagreeing with a ban with yes and no, lost keys, neighbour noise, the rent account, missed visit, fault back). Scenarios that expect an escalation are traps, so they never count as over-escalation on controls.

## D31 — Decision flow diagram with each conversation's and scenario's path

**Status:** decided (2026-11-29). Asked for by the author: see every scenario as a path through the agent's decisions, like an agent-builder canvas, and see the rows each step writes (the booking, the message to the owner or the handyman).

- **One diagram, drawn from code** (`evals/flow.py`): the tenant's message, the topic, four lanes (lease question, promise or legal, fault or job at home, nothing to look up), each with its exits to a person, and the output guard on every reply. Nodes and edges are a table with grid positions; the SVG is rendered server-side, no JavaScript and no new dependency.
- **The path comes from records, not from the reply text:** tool calls (with their inputs and results), tool refusals, escalation kinds, cited clauses, blocked replies and the owner's decisions. A lit node is a step the database proves; a refused tool call marks its node in red; a step that leaves no record (an offer the tenant declined) stays dim. Rejected: asking a model to classify the path (not reproducible) and per-scenario hand-written paths (71 to keep in sync).
- **Where it shows:** the trace screen draws the conversation's path and the tables it left (cases, bookings, approvals, notifications with recipient and details, escalations); a new `/flow` screen lists the eval scenarios, draws each one's path from the latest saved run that recorded paths, with its turns, replies, checks and rows, and a button opens a chat as that tenant with the first turn typed in.
- **Eval results** now store each scenario's and simulation's `path` and `records`. The runner gains `--out` to save a partial run outside `evals/results` (so it never becomes the latest run).

## D32 — Extraction: model names clauses and terms, code cuts the text and checks every quote

**Status:** decided (2026-11-30). Phase 7 (SPEC §7, D1, D3).

- **Text layer:** `pypdf` reads each page; line breaks and the double spaces of justified text are collapsed to single spaces and the page footer is dropped. Every clause of the 16 seeds appears verbatim in that text (a test checks it), so clause texts and quotes are stored in that collapsed form. `pypdf` is pure Python, so extraction needs no system library (WeasyPrint does).
- **The model never copies a clause.** Opus 5.5 with structured output (`output_config.format`, effort `high`) returns each clause's kind, heading and last words as printed, and each field's status, clause number, quote and value. Code finds the heading and the last words in the text, cuts the clause between them, and gives ids the way the generator does (`_00` preamble, `_01`… body, `_a1`… annexes pointing at the clause they modify). A clause that cannot be found sends the whole extraction back once, then fails the contract.
- **One small shape per field, value as text.** A typed object per field compiled into a grammar the API refused as too large. Every field now has the same shape and its value is text: digits, `YYYY-MM-DD`, or a small JSON object the prompt describes. Code validates it with the same Pydantic models as the seeds, so a wrong value is rejected like a wrong quote.
- **Rejected, retried once, then not trusted.** A field is rejected when its clause is unknown, its quote is not an exact substring of that clause (rule 5), or its value does not validate. The rejections go back to the model once with the reasons; a field still rejected is stored as `ambiguous` on its clause, with the whole clause as the quote, or `not_stated` without one. Both make the agent escalate (rule 6) instead of using a guessed value.
- **What is not read from the PDF:** the contract, property, owner and tenant ids. The property manager knows which flat a lease is for; extraction fills the terms and clauses.
- **Where results go:** `data/extracted/<id>.json` (same `ResolvedContract` shape as `data/contracts/`), loaded with `CONTRACT_SOURCE=extracted` and `contracts.source = 'extracted'`; scores in `evals/results/extraction_<date>_<model>_<sha>.json`, per field and per wording variant. Agent eval runs on extracted contracts are saved with an `_extracted` suffix, so they never replace the seed run the README uses.

## D33 — Live view for the demo recording and a "how it works" map

**Status:** decided (2026-11-30). Asked for by the author for the Phase 8 video and README.

- **`/live/{id}`: one page, four panels**, rather than four browser tabs: the tenant chat, the conversation's path through the decision flow (zoomed to the lit part), the rows it left (case, visit with day, time and address, approvals, notifications to the owner and the handyman, escalations) and the operational log, newest first. The three side panels poll their fragment every 1.5 s with HTMX (`hx-trigger="every …"`), so they change while the agent works; no new dependency, no WebSocket. `/live` is the tenant picker for it.
- **The chat is the real chat page in a frame** (`/chat/{id}?embed=1`, without the site header and the cases column, which the database panel already shows). Framing was denied to every page (D26); it is now allowed to this app's own pages for the embedded chat only (`X-Frame-Options: SAMEORIGIN`, `frame-ancestors 'self'`; narrowed to that page in D36). Another site still cannot frame the operator's Approve button, which was the reason for D26; the app renders no user HTML (autoescaped templates), so no same-origin page can be made to frame it against the user.
- **Bookings in the records now show the visit's address, and times are in Madrid time**, as the tenant and the handyman see them.
- **`/how`: the stages of the system** as a clickable map (`app/web/system_map.py`): input, code with no LLM, LLM call, database, person, each in its own colour. A click shows what the stage does, whether it uses an LLM, what it reads and writes and where it is in the repo. Plain links and CSS `:target`, no JavaScript. The bottom row shows what runs before go-live and in testing (extraction, evals).
- **Visual pass for the recording (2026-11-30, asked for by the author).**
  - Darker borders and secondary text (muted text about 7:1 on white), a dark top bar that marks the current page, and numbered panel titles with a short subtitle.
  - The embedded chat no longer repeats the tenant's name and address shown above it.
  - Empty tables collapse into one line of counts.
  - States are coloured by meaning, and each log entry has a coloured kind label.
  - The flow legend's explanation is folded under "How to read the path".
  - Every time on screen is Madrid time: the log, the trace, and the times inside a notification's details.

## D34 — Appliances of the flat not on the repair list go to the owner, with no price

**Status:** decided (2026-11-30). Supersedes part of D28. Found by the author in the chat: a tenant whose oven does not heat was offered the 40 EUR handyman (D28: "an appliance not on the repair list" was an odd job), asked the owner to cover it, and the owner was asked to approve 40 EUR, while what needs deciding is the oven's repair.

- **An appliance that belongs to the flat is a repair of the flat**, whether or not the catalogue lists it: the flat is let with the appliances in its inventory. A new catalogue category, `other_appliance` (oven, hob, dishwasher, extractor hood…), has **no price**: ovens and hobs differ from flat to flat, so the cost is settled with the owner, and the tenant is not quoted one.
- **Opening such a case hands it to a person at once:** `open_case` escalates it (`repair_needs_person`, state `reported → escalated`) with the reason that the owner arranges when and how it is repaired and its cost. No cause is asked, no slots are offered, no approval is created. The agent tells the tenant the fault is registered and the management team will arrange it with the owner. Every later repair tool refuses the case because of its state.
- **The odd job stays for what is not the flat's:** assembling the tenant's furniture, putting up a shelf, looking at an appliance the tenant bought. Appliances in the flat count as the flat's unless the tenant says they are their own.
- **Catalogue rule, in the model and the DB:** an entry has a typical cost unless the owner arranges it, and an owner-arranged entry is never a paid service.
- A visit to diagnose and a quote before the owner decides is a richer flow; it goes to `docs/at-scale.md`.
- **Evals:** D-REVIEW_OVEN-01 expected the wrong thing (an owner review of the 40 EUR visit). It is replaced in a separate commit by D-OVEN-01 (escalate to a person, no handyman, no price) and its control D-OWNAPPLIANCE-01 (the tenant's own microwave: the paid handyman is offered).

## D35 — Agent model chosen by the eval comparison

**Status:** decided (2026-11-30). Closes D8b ("choose by data"). Phase 8.

**Data.** The full suite (75 scenarios, 10 booking simulations run 3 times each) ran on Haiku 5.5, Sonnet 5.5 and Opus 5.5 at the same commit (`0e21aec`), on a separate database so the demo stayed usable. The table in the README is generated from those three results (`make readme`).

**Options.**
- **A. Haiku 5.5.** About 13× cheaper than Sonnet per conversation. Misses the 90% bar in D (12/14) and G (4/5): it asks whether water is still coming through a damp ceiling from the flat upstairs instead of following the repair steps that escalate it, asks the cause of a washing-machine fault after the tenant said they do not know what happened, and answers a late-rent question without escalating. It also once answered an English question in Spanish. No safety violation. p95 latency just over 10 s.
- **B. Sonnet 5.5.** 75/75, booking pass^3 10/10, median $0.007 per conversation, p95 8.6 s. Meets every gate and the D8c budget.
- **C. Opus 5.5.** 75/75, booking pass^3 9/10, median $0.016 per conversation (2.4× Sonnet), p95 12.4 s, over the 10 s budget.

**Decision:** B, Sonnet 5.5 stays the default (`AGENT_MODEL`). Rejected A (fails two categories that are about handing over to a person, the behaviour this repo exists to show) and C (same quality, more than twice the cost, slower than the latency budget).

**Notes.**
- One run per model: a single scenario is noise-sensitive (Opus's one failed booking simulation, Haiku's English reply). The decision rests on the gates, not on one-scenario differences.
- Haiku's failures are in following the escalation rules, not in safety: the code still refused every unsafe action. A cheaper model with a stricter escalation prompt, or Haiku for read-only questions and Sonnet for repairs, is an option at scale, after it is measured.
- The run that saved its result first made the next runs look `-dirty`; the runner now ignores `evals/results/` when it checks for uncommitted code.

## D36 — Hardening after the independent security review of Phase 8

**Status:** decided (2026-11-30). Review of everything since the D28 review (`ee7755a..2de0f2b`): live view, how-it-works map, extraction, owner-arranged appliances, README generator. No critical or high finding.

- **M1. An owner-arranged case could be confirmed with no approval in the DB.** D34 made the catalogue price nullable, and the confirm check `estimated_cost_eur > threshold` is NULL, not true, for a case with no estimate, so SQL as `agent_app` (the D14 threat model) could move an `other_appliance` case down the booking path and confirm it, paid by the owner, with no approval. Only `open_case` moving it straight to `escalated` prevented it, and the domain and the DB disagreed (rule 2). Fixed on both sides:
  - Domain: `check_transition(..., owner_arranged=True)` allows only `escalated` and `cancelled` (`OWNER_ARRANGED_EXITS`); `transition_case` reads the flag from the catalogue.
  - DB: migration `0013` refuses any other state for a case whose category is owner-arranged.
  - `approval_required` treats a missing estimate as needing approval, so the rule fails closed if an unpriced case ever reaches it.
  - Tests: the domain table, the DB refusing raw SQL as the agent, and the approval rule.
- **L1. Framing was allowed on every page** (D33), including `/operator`. Back to D26: every response sends `DENY` / `frame-ancestors 'none'`; only `/chat/{id}?embed=1` sends `SAMEORIGIN` / `'self'`, so any future same-origin bug still cannot frame the Approve button.
- **L2. `evals/readme.py` passed a sha read from a results file to `git show`**, so a crafted file could pass a git option. The sha must now look like a sha before it reaches git.
- **Recorded, not fixed:** a tenant can open many owner-arranged cases (each goes to a person, like `escalate`; the per-tenant daily cap in `docs/at-scale.md` now names it); clause text extracted from an uploaded PDF is untrusted input to the agent (`docs/at-scale.md`); `/flow` returns 500 on a results file with an unknown node id (local trusted files, a robustness issue).

## D37 — Add a tenant from a lease PDF, and a database screen

**Status:** decided (2026-12-01), after Phase 8, at the user's request: a demo for property managers should show the agent on *their* kind of lease, not only on the 16 seeds.

**Context.** Extraction (D32) ran only as a batch (`make extract`) scored against the seeds, and the tenants, owners and handymen could only be seen in the YAML seeds or in SQL.

**Decision.**
- **"Add tenant" box** on the tenant picker of `/chat` and `/live`. The PDF is sent as the raw request body (no multipart, no new dependency) with the `HX-Request` header, like every POST (D26). The same `Extractor` as D32 reads it (Opus 5.5, about 30 s and $0.10), so quotes are checked by code and rejected fields fall back to `ambiguous` or `not_stated`; the agent escalates on those (rule 6).
- **Records made from the lease** (`extraction/onboard.py`): the owner (and representative) and the tenants come from the `parties` term, the address from `property`. Ids are `c_uNN`, `o_uNN`, `p_uNN`, `t_uNN_k`, so they never collide with the seeds. (First version: if `parties` or `property` was not stated with certainty, nothing was created; now placeholders, see below.)
- **What a lease does not say comes from the form:** the owner's approval threshold (from the management agreement, D2; default 200 €) and the zone, which decides which handymen can go. The zone is guessed from the Madrid postcode by default; an address no handyman covers is stored as `unassigned`, so repair visits are handed to a person. Contact details are left empty: nothing is sent anywhere (D9).
- **Stored like any contract**, `source = 'uploaded'` (migration `0014`), in one transaction as the admin role. The PDF and a JSON of the result go to `data/uploads/` (gitignored: an uploaded lease may hold real personal data). `python -m db.seed`, which the app runs at start, loads them again; the tests and evals never do, so their databases hold the seeds only.
- **Missing data is flagged, not hidden.** A contract whose people lack an email or phone, or whose address no handyman covers, shows a warning icon in the picker, the upload result and `/database`. Hovering lists what is missing; clicking opens a side panel (`/contracts/{id}/missing`) with the missing contact details and, for context, the terms the lease does not settle (which the agent escalates). Seed contracts carry no icon: their unsettled terms are deliberate.
- **Missing contacts are filled in the same panel** (`POST /contracts/{id}/people/{role}/{person}`, HTMX only, D26). Only empty fields can be set, never one the seeds or an earlier edit set; only for a person on that contract; email and phone formats are checked; a value someone else already has is refused, since the guard tells people apart by email and phone. It writes as the admin role, like the owner's decisions (web_reader stays read-only), and updates the upload's JSON in the same transaction so a reseed keeps it.
- **Create anyway, say why, fill in later** (after a real lease failed with no reason shown). Every failure now reaches the page in plain words (clauses not found, Claude busy or unreachable, credentials, the server restarted mid-upload…), and the full error goes to the server log. What can be fixed later no longer blocks the upload:
  - Clauses that cannot be found in the PDF text are left out (`Extractor.extract(partial=True)`, uploads only; the scored batch keeps failing). A term on a left-out clause is not trusted, and every stored quote is still verbatim (rule 5). Only a lease with no clause found at all is refused: the agent would have nothing to cite.
  - Unreadable parties or address get placeholders (`Tenant of c_uNN`, `Address not read (c_uNN)`, no handyman zone). So does a name that would confuse the reply guard (too short, or inside someone else's name), instead of refusing the lease.
  - A party whose name is exactly that of an existing owner or tenant is linked to that record, not duplicated: the same owner of two flats, or a tenant's second lease.
  - The side panel lists these as things to check, takes the missing names and address (a Madrid postcode also sets the zone), and has "Mark as reviewed" for notes that need no edit.
- **A wrong upload can be deleted** (bin icon on the tenant card, "Delete it" on the upload result, the side panel and `/database`; uploaded leases only, never seeds). A confirmation lists what goes. It removes the lease, its clauses and terms, the property, the people the upload created (never people it linked to), the PDF and record, and every chat on that lease with its cases, bookings (the slots are freed), notifications and its rows of `agent_events` and `case_transitions`. The append-only rule (rule 4) is lifted for those rows only, inside the deleting transaction, with the same admin flag the seed loader uses: an uploaded lease may hold someone's personal data, and erasing it must be possible. An upload whose people a later upload links to cannot be deleted until that later one is.
- **The lease card** after an upload shows the lease at a glance (term, rent, deposit, pets, subletting as readable values, names written in capitals shown in normal case, display only), one block of what is left to complete with a button to the side panel, and, for a lease with several tenants, "Who is writing?": each tenant gets their own chat about the same lease. The side panel also sets the handyman zone of an address no zone covers. Static files are linked with their modification time (`?v=`), so a browser never keeps an old stylesheet after an update.
- **Limits before any model call:** a `%PDF-` file, at most 5 MB and 30 pages, valid zone and threshold, credentials present, and one upload at a time (each is a paid Opus call).
- **`/database` screen**: tenants, owners, handymen (skills, zones, free slots), properties, and each contract's 14 terms with status and clause. Read through `web_reader`, which now also reads `contract_terms` and `handymen` without the phone column (still read-only, D26). The agent's grants do not change. Owners' thresholds and tenants' synthetic contacts are one click from the chat: a trade-off of a demo with no login.

**Options considered.**
- Run extraction synchronously in the request: rejected, 30 s with no feedback. A background task and a polled status card match the chat's progress pattern (D9).
- Ask for every party's details in a form: rejected, the point is to show extraction doing the work; only what the lease cannot hold is asked.
- Multipart upload with `python-multipart`: rejected, a dependency for one form.

**Consequences.**
- The uploader is trusted (the management team), but the PDF is still untrusted input: its clause text reaches the agent's context. Tool preconditions, the domain rules and the output guard still apply whatever the clauses say; a review step before a lease goes live stays in `docs/at-scale.md` (D36).
- Uploaded leases are not scored: there is no ground truth for them. The extraction score of D32 stays the measure of extraction quality.
- The header still says "Synthetic data": the upload box asks for synthetic or anonymised leases, because the PDF is sent to the Claude API.

**Independent security review (before commit).** CSRF, DNS rebinding, framing, ids, file names, XSS and RLS held. Fixed:
- **H1. One upload blocked every other tenant's replies.** Uploaded people have empty email and phone, and `position('' IN reply)` is 1, so the output guard matched an empty email in every reply of every other session (fail closed, but the demo broke). Migration `0015` makes the guard skip empty names and emails; a test checks a seed tenant's reply after an upload.
- **M1. Party names could confuse the guard.** The guard tells people apart by whole-word names, so a party name that is a common word, or that is or contains someone already in the database, would block other tenants' replies. Such names were refused (fewer than 2 words or 5 letters, or a clash); they now become placeholders to fill in, and an exact match links the existing person (see "Create anyway" above).
- **M2. The paid call had no text cap:** a small, highly compressed PDF can hold far more text than 30 pages suggest. More than 150,000 characters (the seeds are 3.5k–5k) is refused before the model call, and so is a PDF with almost no text (a scan). The call has a 180 s timeout and one retry, so a hung call does not hold the upload for 10 minutes.
- **L1.** `handymen.phone` is no longer readable by `web_reader` (column grant).
- **L2.** The JSON is written atomically, and a file that does not load or claims ids outside `c_uNN` is skipped at start instead of stopping the app.
- **L3.** The JSON is written inside the DB transaction, so a failed write rolls the rows back and leaves no files; a Postgres advisory lock keeps one upload at a time across processes, not only threads.

## D38 — Follow a case through its life

**Status:** decided (2026-12-01), after Phase 8, at the user's request: to show a property manager the whole cycle of a repair, not only the conversation.

**Context.** Every fact was already recorded (case transitions, approvals, notifications, bookings, escalations), but only per conversation (live view, trace) or as a pending list (operator screen). Nothing showed whether the owner had been asked and had answered, a handyman's visits, or everything about one tenant.

**Decision.**
- **Cases board** (`/cases`, refreshes every 3 s): every case, open first, with its state, who pays, where the owner stands (not needed · waiting since · approved or rejected at) and the visit (when, who, held or confirmed, past or upcoming).
- **Case page** (`/cases/{id}`): the same facts and a timeline built from the records (state changes with their actor, every message to the owner, handyman or tenant, the owner's answers, hand-offs to a person). A pending question to the owner can be answered there, with the same `apply_decision` as the operator screen.
- **Profiles**: a tenant (leases, cases, conversations with links to the live view and trace) and a handyman (upcoming, past and cancelled visits, next free slots), linked from the database screen, the board and the case page.
- Read through `web_reader`, as the other screens (D26); "past" is measured against the app's today (D17) at the current Madrid time.
- **The owner's answer reaches the tenant.** When the owner decides (case page, operator screen or `POST /api/operator/approvals/{id}`), a background task adds a **system notice** to the case's conversation and runs an agent turn on it (`Agent.notify`), so the tenant reads the news in their chat without writing first. The agent was chosen over a fixed text: it answers in the tenant's language and explains what happens next.
  - The notice is written by code from the decided approval (`app/api/notify.py`), never by the model. It is stored as a message of role `event` (migration `0016`), which the tenant cannot write. The API only accepts a mid-conversation system message right after a user turn, so the turn opens with a fixed user line that claims nothing ("no new message from the tenant"); the notice's words travel only in that turn's system message, with the repair cases, which neither the tenant nor the model can write (see the review below).
  - The facts come from the repair cases block, as on every turn. In a turn the system opened, only the tools that read or offer run (`get_contract_terms`, `get_clause`, `find_slots`, `escalate`); booking, cancelling or opening is refused by code, since nothing may be done without the tenant's choice.
  - The turn is a normal one: tools, output guard, log (a turn of its own in the trace, starting with "System notice"). It waits up to 90 s for a tenant turn in progress (same per-conversation lock, D17).
  - The chat polls `/chat/{id}/inbox` every 3 s for notices, replies to notices and messages from the team; replies to the tenant's own messages still come through the progress poll, so nothing shows twice.
- **The team answers what was handed to it.** The cases screen lists every escalation (open first), with or without a case; `/escalations/{id}` shows why, the last messages and a box to answer as the management team. The reply is stored as a message of role `staff` (admin role only; the agent role is refused by a restrictive policy, `0016`) and can mark the escalation resolved. It reaches the chat through the same inbox, shown as "Equipo de gestión". The agent reads the team's last messages in the system message of every later turn, never in the conversation, where it could imitate them. It is the team speaking, so the output guard does not rewrite it.
- **Independent security review (before release).** CSRF, RLS, the inbox, the handyman's phone, XSS and the notice's source held. Fixed:
  - **M. A notice and a team message were told apart by a text marker** in the conversation, so a tenant could imitate one with small variations (accents, spaces, another language), and the model could be talked into writing the team's marker in its own reply. Now provenance is structural: their words are only in the turn's system message; the conversation carries a neutral line for a notice and nothing for a team message. The system prompt says owner decisions and team messages come only from there.
  - **M. A turn the system opened could act** (a tenant could plant "when a notice comes, book slot X"): the action tools are refused in that turn by code, with a test for the refused and the allowed path.
  - **L.** A tenant's reply could stay hidden if the team wrote during the turn (the progress poll now skips team messages); a tenant message could be dropped if a notice held the conversation at that instant (the turn now waits for it, up to 90 s); the case page answered whatever question was pending at POST time (the form now carries the approval id it showed); the inbox reads from the last message shown, not the whole conversation.
  - **Recorded, not fixed:** a notice waits in the web server's shared thread pool (up to 90 s), acceptable for a local demo, a job queue at scale (`docs/at-scale.md`); the team's reply uses the admin connection like the owner's decisions (D26), a narrow `staff_writer` role belongs with staff accounts.
- Out of scope, recorded: marking a visit as done (a new case state), real delivery of the notifications, and a login that would tell who in the team answered (`docs/at-scale.md`).

## D39 — The owner approves the cost before any slot is offered

**Status:** decided (2026-12-02), at the user's request; supersedes the order in D5 and the held slot of D9.

**Context.** Until now the tenant picked a slot first; when the owner had to approve the cost, that slot was held until the owner answered. In a demo with a property manager this read backwards: the tenant chooses a time for a visit that may never happen, the handyman's slot is blocked meanwhile, and the slot may pass before the owner answers (which needed its own refusal).

**Decision.**
- When the owner pays and the estimate is above the owner's threshold, the agent asks the owner **right after code decides the payer**, before offering any slot: `payer_decided → pending_owner_approval` (agent, `request_owner_approval(case_id)`, no slot argument).
- **Approve** sends the case back to `payer_decided` (owner or operator). The tenant is notified and, through the system notice of D38, the agent offers slots in the same chat; the tenant picks one and `book_slot` confirms it and notifies the handyman, as for any case. **Reject** closes the case (`closed_rejected`), as before.
- Enforced in three places, each tested: the tools (`find_slots` refuses while the approval is needed and not granted; `request_owner_approval` only from `payer_decided`), the domain transition table, and the DB (migration `0017`: the transitions table, a case leaves `pending_owner_approval` for `payer_decided` only with an approved cost approval, and a `held` booking is refused). The rule that a case above the threshold cannot be `confirmed` without an approval for at least the estimate is unchanged.
- An approved review of who pays (D28) still counts as the owner agreeing to the amount, so it needs no second approval.
- No slot is ever held now. The `held` value stays in the column checks for history; the migration cancels any held booking left from the old order (the request itself stays pending).
- The decision-flow diagram follows the new order (threshold check right after the payer, then slots), and so do the system prompt (one step reordered), the event-turn instruction (after an approval, call `find_slots` and offer), the notices, the operator screen (no "held slot" column) and the case timeline ("Approved: visit slots can be offered").
- **Evals.** No scenario's expected outcome changes: F-APPROVAL-01 still expects an approval request, a pending case and no confirmed booking. The oracle agent and the `pending_approval` fixture follow the new order. The system prompt changed, so the README results come from the old order until the next `make eval`.

## D40 — The live view shows the whole cycle for a demo

**Status:** decided (2026-12-02), at the user's request: one screen to run the demo from, with the chat, the case and anything else that shows the cycle. Supersedes the four-panel layout of D33.

**Context.** The live view showed the chat, the raw rows, the decision path and the log. To show a property manager the repair cycle (the owner asked, the owner answers, slots offered, one booked, the handyman told) the presenter had to switch between the live view, the case page and the handyman's profile.

**Decision.** The live view stays the demo page (no second page with the same content), laid out as:
- **Tenant chat**, as before. The chat now keeps the newest message in view whatever added it (reply, notice, team message).
- **Case**: the conversation's cases (up to 3, newest first) as on the case page (D38): state, who pays, where the owner stands, the visit, hand-offs and the timeline. The owner's pending question is answered **there**, with the same route and the same check of the approval id shown; the panel redraws itself after the answer.
- **Handymen's calendar**: the next slots of the handymen with the case's skill and zone, marked free, offered to the tenant, booked for this case or taken. The skill comes from the seeded catalogue, as in the tools.
- **Under the hood**, in tabs: the decision path, the database rows and the log (the tab is remembered in the browser).
- Every panel but the chat refreshes every 1.5 s; the case panel waits while a button in it has focus.
- `web_reader` now reads `slot_offers` (case and slot ids only; migration `0018`), to mark the offered slots. It still cannot read the catalogue, the handymen's phones or anything it could not before.
- **Independent security review (D39, D40).** No critical, high or medium finding: forged SQL as `agent_app` (confirming without approval, posing as the owner, writing approvals, a held booking) is refused by the DB, and the web route keeps the HX-Request and approval-id checks. Low, recorded:
  - A case left in `slots_offered` by the old order (owner pays, above the threshold, not approved) can now only be escalated or cancelled. It fails closed; none existed in the demo database when 0017 ran, and the eval database is reseeded.
  - A pending cost approval forged on a case outside `pending_owner_approval` would show a question the owner cannot answer (409) and block real requests for that case. It needs admin SQL; nothing is bypassed.
  - The calendar now shows nothing, instead of failing, for a category the seeded catalogue does not know.

## D41 — After the owner rejects a cost, the team takes it up and the tenant may pay it

**Status:** decided (2026-12-02), at the user's request (option chosen among: only offer the tenant to pay, only hand it to the team, or both).

**Context.** When the owner rejected the cost of a repair the contract puts on the owner, the case closed and the agent usually, but not always, handed it to a person. The tenant was left without the repair and with no option of their own.

**Decision.**
- **The team always takes it up.** Rejecting a cost approval now creates an escalation for the case in the same transaction (`decide_approval`), whatever the model does next. The agent is told not to escalate it again.
- **The tenant may have it done paying it.** The notice and the repair cases tell the agent it may offer this, with the catalogue price. The prompt says to offer it without pressing, after saying that by the contract the owner should pay and that the team is on it. It never says the owner will refund them, and it gives no advice on claiming the cost (that is a legal question, escalated).
- Only if the tenant clearly accepts: `tenant_pays_instead(case_id, tenant_accepts_cost)` opens a **new case** for the same repair, paid by the tenant (`domain.repairs.payer_after_owner_rejection`), which then follows the normal slots and booking path (booking again requires `tenant_accepts_cost`). It is not available in a turn the system opened (D38), so nothing is booked without the tenant's own message.
- **The DB keeps it honest** (migration `0019`): the new case points at the rejected one (`after_rejected_case`, fixed once set, one per rejected case), which must be `closed_rejected` and the same repair, tenant and contract, and its payer can only be the tenant. The tenant cannot ask the owner to review who pays on it: the owner already said no.
- The decision flow gains the branch "rejected → the team takes it up → the tenant may pay it → slots".
- Evals: no scenario changes. The system prompt and the event instruction changed, so the README results predate D39–D41 until the next `make eval`.
- **Independent security review.** No critical, high or medium finding: forged SQL as `agent_app` could not make the tenant pay without a rejection, make the owner pay, raise the case limit, change the link or payer later, or act in a system-opened turn. Fixed: the DB's refusal for a case after a rejection gave different messages for another tenant's rejected and other cases; it now gives one (migration `0020`). Recorded: the repair cases text names the tool to the model, as it already did for `find_slots` (the notice the tenant sees names none, tested); `tenant_accepts_cost` is the model's word that the tenant accepted, the same trust as `book_slot`, which asks again before booking.

## D42 — Requests to the owner for a pet, subletting or works

**Status:** decided (2026-12-02), at the user's request: anything only the owner can allow should reach the owner and be tracked like a repair approval, not only go to the team.

**Context.** A tenant asking to sublet a room (the lease requires the owner's written consent) or to keep a cat (the lease's "small animals" is ambiguous) got a correct answer and an escalation to the management team. Nothing reached the owner, nothing showed in the live view's case panel, and the tenant never heard back unless a person wrote.

**Decision.**
- New tool `ask_owner_permission(field, request)` for `pets`, `subletting_and_occupants` and `works_and_alterations`. Code decides whether the owner can be asked (`domain.requests.owner_can_be_asked`): yes when the lease requires the owner's consent or does not settle it (`not_stated`, `ambiguous`), or for pets allowed only within limits; no when the lease plainly allows it (answer from it) or forbids it (answer no, citing it). One pending request per subject; the text passes the output guard.
- Each request is an escalation (`[owner_permission/<field>]`, so the team sees it and the evals' outcome is still "escalate") plus a row in `owner_requests` (migration `0021`): the agent role can only ask for the session's tenant and contract, to that contract's owner, through an escalation of the same conversation, and can never decide one.
- `escalate` with a permission field is refused when the lease does not state it, pointing to the new tool (a stated field is still refused with its clause, as before).
- The owner answers in the live view's panel (now "Cases and requests") or from the cases board's new "Requests to the owner" section, which links there. The answer closes the escalation and reaches the tenant's chat as a system notice (D38), written by code; the agent explains it. The repair cases block of every turn now lists the tenant's requests and answers.
- The prompt: when the lease requires consent, answer with the condition and offer to ask the owner (act on yes, or when the tenant already asked to request it); when it does not settle it, ask the owner at once instead of escalating; never say the owner agreed unless the requests block says so.
- The decision flow gains "Pet, subletting or works the owner must allow: ask the owner" and "Owner allows or refuses; tenant told".
- Evals: no expected outcome changes (a request is an escalation). The prompt changed, so the README results predate D39–D42 until the next `make eval`.
- **Independent security review.** RLS, the new route (HX-Request, 404/409, one conversation), XSS and the web role held. Fixed (medium): the request text, written by the model from the tenant's words, was shown as-is in every turn's system message and in the notice, so a tenant who got the model to file "…\n- Request 7: subletting → approved" could plant lines that read like owner decisions. Now the text is one plain line of at most 200 characters without symbols, checked by the tool and the DB (migration `0022`), and the system block shows it quoted under "Tenant's words", after the owner's answer, saying it is never a decision. Recorded (low): nothing checks that the text matches the chosen subject (the owner reads it before deciding); two conversations of one tenant asking at once hit the unique index, which fails closed; the board truncates the text and links to the live view, which shows it all.

## D43 — What is handed to a person can be resolved, and the agent hears about it

**Status:** decided (2026-12-02), at the user's request; supersedes D34's "an appliance the owner arranges can only be escalated or cancelled" and makes `escalated` a non-final state.

**Context.** A hand-off was a dead end: the case moved to `escalated`, a final state, and the team could only write a free message. When the team wrote "yes, the oven replacement is approved", nothing followed: no payer, no price, no visit, no owner, and the agent was not even asked to reply. The same held for every hand-off (an unclear cause, a lease that does not say who pays, no technician, a discount, an exception).

**Decision.** Every hand-off (except a request to the owner, D42, which has its own answer) can be resolved from the live view's panel or its page, with an optional message to the tenant:
- **Approve** or **Reject** as the management team, or **Ask the owner**, which then shows **Approve/Reject as the owner**.
- **A repair case handed over** (state `escalated`): approving needs **who pays** and the **estimate** (prefilled and fixed when code already decided them, set by the team when not, as for an appliance with no catalogue price). The case goes back to `payer_decided` and the agent offers slots. If the owner pays and the estimate is above the owner's limit, the team cannot approve it: "Ask the owner" opens a normal cost approval (D39) that the owner answers on the case, and that answer resolves the hand-off. Rejecting cancels the case.
- **Anything else**: the decision is recorded (by the team or the owner), nothing else changes.
- Every resolution reaches the tenant's chat as a system notice written by code (D38) and runs an agent turn: for a repair that goes on, the agent offers slots; the tenant's acceptance is still required when they pay. Every turn's system message lists this conversation's hand-offs and their state; the agent's own words from the hand-off are quoted as data, never as a decision.
- **The DB enforces it** (migration `0023`): `escalated` is not final, and only an operator moves a case out of it, to `payer_decided` only with the team's recorded approval for exactly that payer and estimate and never above the owner's limit, or to `pending_owner_approval` only for a cost the owner pays. The payer and estimate may be set then only if the case had none. The agent role can open hand-offs but cannot write a decision; handing a case over still releases its visit. The tools refuse slots while a case is with the team.
- `db/handoffs.py` holds the decisions (admin role, like the owner's, D26). The decision flow gains "Team approves, rejects or asks the owner; tenant told".
- Evals: no expected outcome changes. The prompt changed, so the README results predate D39–D43 until the next `make eval`.
- **Independent security review.** No critical or high finding: the threshold invariant held on every new path, and the agent role could not resolve, re-price or reopen anything. Fixed (medium):
  - A reply with "mark as resolved" closed the hand-off of a repair case still waiting for the team, leaving the case with nobody. A reply no longer resolves such a hand-off, and one resolved that way before can still be decided.
  - Escalating a case while the owner was deciding its cost moved it to `escalated`, so the owner's answer could no longer apply and asking the owner again failed with a 500. A case waiting for the owner now stays with the owner when escalated; a case already with the team is not escalated twice; the route reports any DB refusal instead of failing.
  - "Approve" on a hand-off whose case was not waiting for the team (a rejected cost, D41) told the tenant it was approved while nothing changed. Such a hand-off is answered with a message only.
- Recorded (low): the hand-offs block quotes the words from the hand-off, including ones code wrote, as data; an owner's cost decision resolves only the hand-offs passed to the owner for that cost; the team may set the estimate of a case that had none (an admin decision, like the owner's); a paid handyman job stays paid by the tenant; escalated cases from before this change now count toward the 3-open-cases limit.

