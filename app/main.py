"""FastAPI entry point."""

import psycopg
from fastapi import FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from app.api.conversations import router as conversations
from app.api.operator import router as operator
from app.config import get_settings

app = FastAPI(title="property-agent")
# Bound to localhost (D21) and, against DNS rebinding, answering only to local host names (D25).
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
app.include_router(conversations)
app.include_router(operator)


@app.get("/health")
def health() -> JSONResponse:
    """Liveness: the app is up and can run a query on Postgres."""
    try:
        with psycopg.connect(get_settings().database_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error:
        return JSONResponse({"status": "error", "db": "unreachable"}, status_code=503)
    return JSONResponse({"status": "ok", "db": "ok"})
