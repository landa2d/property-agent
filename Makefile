.PHONY: install test lint format data eval eval-stub

# WeasyPrint loads pango through dlopen; on macOS point it at Homebrew's libraries.
ifeq ($(shell uname),Darwin)
  LIBS := DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib
endif

install:  ## Install dependencies and git hooks
	uv sync
	pre-commit install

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

eval:
	@echo "make eval: arrives in Phase 4 (agent, read-only)"; exit 1

eval-stub:
	@echo "make eval-stub: arrives in Phase 3 (eval harness)"; exit 1
