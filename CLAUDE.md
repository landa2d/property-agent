# CLAUDE.md

Tenant-facing agent for rental property managers: answers from the tenant's own lease with clause citations, refuses and escalates by contract, and books repairs under rules and permissions. Read `docs/SPEC.md`, `docs/DECISIONS.md`, `docs/EVALS.md` and `docs/PHASES.md` before starting work.

## Working rules
- Work one phase at a time (`docs/PHASES.md`). Do not start the next phase until the current one meets its "Done when" and CI is green.
- Anything outside SPEC §2 "In V1" goes to `docs/at-scale.md`, not into code. Ask before expanding scope.
- A design change needs a new or superseding entry in `docs/DECISIONS.md` in the same commit.
- Everything in the repo is in English: code, comments, docs, commits. Exception (D12): lease content (clause library, generated contracts) and tenant-facing text (scenario turns, chat screen) are in Spanish; the agent replies in the tenant's language (D29).

## Stack
Python 3.12 · uv · FastAPI · Jinja2 + HTMX · Pydantic v2 · psycopg 3 · Postgres (Docker Compose) · official `anthropic` Python SDK · WeasyPrint · pytest · ruff · gitleaks.
Add a dependency only with a one-line reason in the PR description.

## Commands
```
docker compose up        # start Postgres + app, run migrations, load seeds (localhost:8000)
make test                # pytest (needs Postgres; no API key)
make lint                # ruff check + ruff format --check
make data                # regenerate seeds -> PDFs (deterministic)
make eval                # LLM evals (needs `ant auth login` or a key; costs money)
make eval-stub           # eval harness against the stub agent (free)
make eval-judge          # calibrate the narrow judge on 30 hand labels (needs login; cents)
make extract             # PDFs -> data/extracted/ with Opus 5.5, scored against the seeds (~$1.50)
make eval-extracted      # agent evals on the extracted contracts (CONTRACT_SOURCE=extracted)
make readme              # regenerate the README results tables from evals/results/
```

## Layout
```
app/          FastAPI app: api/, web/ (templates, static)
agent/        loop.py, context.py, tools/, prompts/, output_guard.py
domain/       Pydantic models, case state machine, payer rules
db/           migrations/*.sql (plain SQL), seed loader
data/         seeds/*.yaml, clause_library/, generator/, contracts/ (generated PDFs)
extraction/   PDF -> schema, quote validator
evals/        scenarios/, sims/, graders/, runner.py, results/
tests/
docs/         SPEC.md, DECISIONS.md, EVALS.md, PHASES.md, at-scale.md, demo/
```

## Non-negotiable rules (the point of this repo)
1. **Identity never comes from the model.** Tools take no `tenant_id` or `contract_id`; they come from the server session. Each tool call runs in its own short transaction (`db.session.tenant_transaction`) that sets `app.tenant_id` and `app.contract_id`, as role `agent_app` (D16, D17).
2. **Code decides, the model explains.** `domain/` decides payer, approval requirement and which case transitions to attempt; the cost estimate comes from `repair_catalog`. The DB only enforces invariants whose violation is a safety bug, and each has a domain counterpart with a test that they agree (D16). The model classifies the fault cause and writes the reply.
3. **Preconditions live in tools.** Every action tool checks its preconditions and returns an explanatory error (`is_error: true`) when unmet. Each precondition has a unit test for the allowed and the refused path.
4. **Every step is logged.** Every model call, tool call, tool error, state change and blocked output writes an `agent_events` row. `agent_events` is append-only.
5. **Quotes are verbatim.** A stored quote must be an exact substring of its clause text; the validator rejects anything else.
6. **No statutory gap-filling.** `not_stated` or `ambiguous` → escalate.
7. **Output guard runs on every reply** before it is stored or shown.

## Claude API usage
- Model IDs only in `app/config.py` (env-overridable). Default agent model: `claude-sonnet-5-5`; extraction: `claude-opus-5-5`; simulated tenant and judge: `claude-haiku-5-5`.
- Own tool-use loop on the Messages API; no Tool Runner, no Managed Agents (D8a).
- Opus 5.5 and Sonnet 5.5 reject forced `tool_choice` (`any`/`tool`): use `auto` and `strict: true` on tool definitions. Use structured outputs (`output_config.format`) for extraction.
- Keep the prompt prefix stable (tools → system → contract summary) so prompt caching works; nothing volatile (timestamps, IDs) before the last cache breakpoint.
- API behaviour changes often: check the current Anthropic docs before using a parameter you have not used in this repo yet.

## Evals
- Scenarios in `evals/scenarios/*.yaml` and `evals/sims/*.yaml` follow the schema in `docs/EVALS.md`. Do not edit a scenario's expected outcome to make it pass; if a scenario is wrong, fix it in a separate commit that says why.
- Every trap scenario keeps its control twin.
- Results go to `evals/results/<date>_<agent>-<model>_<sha>.json`; the README table is generated from the latest result, never hand-edited.
- Running evals wipes and reseeds the database `DATABASE_URL` points at.

## Data and secrets
- Only synthetic data. Never commit real names, IDs, bank accounts, addresses, or real contracts.
- Local runs authenticate with `ant auth login` (short-lived token, no key on disk; D19). An `ANTHROPIC_API_KEY` is only a fallback, kept in a password manager or in `.env` (gitignored). `.env.example` has no values.

## Git
- Small commits, imperative subject (`Add RLS policies for tenant-scoped tables`), one concern per commit.
- CI on every push: ruff, pytest (with Postgres service), seed/scenario schema validation, deterministic checks, gitleaks. LLM evals run only via manual workflow or `make eval`.
