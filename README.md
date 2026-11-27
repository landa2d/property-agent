# property-agent

Tenant-facing agent for rental property managers: answers from the tenant's own lease with clause citations, refuses and escalates by contract, and books repairs under rules and permissions.

Work in progress. See [docs/SPEC.md](docs/SPEC.md) and [docs/PHASES.md](docs/PHASES.md).

## Run

```
cp .env.example .env
docker compose up --build     # http://localhost:8000/health
```

## Develop

```
make install    # uv sync + pre-commit hooks
make lint
make test       # needs Postgres: docker compose up -d db
```
