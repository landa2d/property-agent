# Phase 0 demo — Skeleton

```
cp .env.example .env          # API key not needed yet
docker compose up --build
curl localhost:8000/health    # {"status":"ok","db":"ok"}
```

Local checks:

```
make install                  # uv sync + pre-commit hooks (gitleaks, ruff)
docker compose up -d db
make lint
make test
```

`/health` returns 503 with `{"db":"unreachable"}` when Postgres is down (covered by a test).
CI runs ruff, pytest against a Postgres service, and gitleaks over the full history.
