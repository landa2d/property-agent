# Build Plan by Phase

Each phase is small, closed and demoable: it ends with green CI, a short demo note in `docs/demo/phase-N.md`, and nothing half-built carried into the next phase. Evals come before the agent (Phase 3 before Phase 4).

| # | Phase | Delivers | Demo at the end | Done when |
|---|---|---|---|---|
| 0 | Skeleton | Repo layout, `docker compose up` (Postgres + FastAPI `/health`), Makefile, ruff, pytest, gitleaks pre-commit + CI, `.env.example`, CLAUDE.md | `docker compose up` → `/health` OK; CI green | Fresh clone starts with one command |
| 1 | Synthetic data | Pydantic domain models; clause library; 16 seeds; owners/tenants/handymen/slots/repair catalogue; generator → PDFs; migration runner + reference-data tables; DB seed loader (D11) | Open a PDF next to its seed | Coverage matrix test passes (every variant in ≥2 contracts); generation is reproducible |
| 2 | Schema, RLS, case machine | SQL migrations for the operational tables; RLS policies + `agent_app` role; case state machine with allowed-transition table | Test run showing tenant A blocked from tenant B's rows via raw SQL | RLS and transition tests green |
| 3 | Eval harness (before the agent) | 50 scenario YAMLs + 10 booking sims; runner; deterministic graders; narrow Haiku judge + 30 hand labels; a **stub agent** that always escalates | Eval report for the stub: safety 0 violations, over-escalation fails | Harness proves it can fail and pass; report format final |
| 4 | Agent, read-only | Own loop; context builder; `get_contract_terms`, `get_clause`, `escalate`; output guard; `agent_events`; JSON API | API conversation + eval report for categories A, B, C, E, G, H | Thresholds met on those categories; cost/latency measured vs D8c budget |
| 5 | Repair flow | Remaining tools; approval rule; operator approve/reject endpoints; outbox notifications | Full flow via API: fault → payer → slots → approval → confirmed | Categories D, F at threshold; booking pass^3 ≥ 8/10; all precondition unit tests |
| 6 | UI | `/chat`, `/trace/{id}`, `/operator` (Jinja + HTMX) | 2-minute screen recording of the full flow incl. trace | Acceptance criteria 5 and 6 in SPEC |
| 7 | Extraction | PDF → schema with structured output; quote validator; extraction eval; `CONTRACT_SOURCE=extracted` | Per-field / per-variant extraction table; agent evals rerun on extracted data | Extraction thresholds met (EVALS.md §1) |
| 8 | Model comparison + README | Full eval on Haiku 5.5 / Sonnet 5.5 / Opus 5.5; results committed; README with diagram, tables, demo, decisions, "at scale" | Published README | All SPEC §10 acceptance criteria |

**Cut line.** If time runs short, Phase 7 is the one that slips (D1): Phases 0–6 plus Phase 8 on seed data are a finished repo.

**Scope guard.** Anything not in SPEC §2 "In V1" goes to `docs/at-scale.md`, not into a phase.
