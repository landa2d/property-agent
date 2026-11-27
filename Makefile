.PHONY: install test lint format data eval eval-stub

install:  ## Install dependencies and git hooks
	uv sync
	pre-commit install

test:  ## Run pytest (needs Postgres: `docker compose up -d db`)
	uv run pytest

lint:  ## ruff check + format check
	uv run ruff check .
	uv run ruff format --check .

format:  ## Apply ruff fixes and formatting
	uv run ruff check --fix .
	uv run ruff format .

data:
	@echo "make data: arrives in Phase 1 (synthetic data)"; exit 1

eval:
	@echo "make eval: arrives in Phase 4 (agent, read-only)"; exit 1

eval-stub:
	@echo "make eval-stub: arrives in Phase 3 (eval harness)"; exit 1
