.PHONY: install test lint format data eval eval-stub eval-judge extract eval-extracted readme

# WeasyPrint loads pango through dlopen; on macOS point it at Homebrew's libraries.
ifeq ($(shell uname),Darwin)
  LIBS := DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib
endif

install:  ## Install dependencies and git hooks
	uv sync
	uvx pre-commit install

test:  ## Run pytest (needs Postgres: `docker compose up -d db`)
	$(LIBS) uv run pytest

lint:  ## ruff check + format check
	uv run ruff check .
	uv run ruff format --check .

format:  ## Apply ruff fixes and formatting
	uv run ruff check --fix .
	uv run ruff format .

data:  ## Render seeds -> data/contracts/*.pdf + *.json (deterministic)
	$(LIBS) uv run python -m data.generator

eval:  ## Full eval on the Claude agent (needs `ant auth login` or a key; costs money; Phase 4+)
	uv run python -m evals.runner --agent claude

eval-stub:  ## Eval harness against the always-escalate stub (free, deterministic)
	uv run python -m evals.runner --agent stub

eval-judge:  ## Calibrate the narrow judge on 30 hand labels (needs `ant auth login` or a key; ~cents)
	uv run python -m evals.graders.judge

extract:  ## PDFs -> data/extracted/*.json with Opus 5.5, scored against the seeds (~$1.50; D32)
	uv run python -m extraction

eval-extracted:  ## Full agent eval on the extracted contracts instead of the seeds (costs money)
	CONTRACT_SOURCE=extracted uv run python -m evals.runner --agent claude

readme:  ## Regenerate the README results tables from evals/results/ (never edit them by hand)
	uv run python -m evals.readme
