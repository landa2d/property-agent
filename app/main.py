"""FastAPI entry point."""

import psycopg
from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.conversations import router as conversations
from app.api.operator import router as operator
from app.config import get_settings
from app.web.routes import STATIC
from app.web.routes import router as web

app = FastAPI(title="property-agent")
# Bound to localhost (D21) and, against DNS rebinding, answering only to local host names (D25).
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.middleware("http")
async def no_framing(request: Request, call_next):
    """No page may be framed by another site: a hidden frame over the operator's Approve
    button would turn a click elsewhere into an owner decision (clickjacking, D26). Only this
    app's own pages may frame them: the live view shows the chat in a frame (D33)."""
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    return response


app.include_router(conversations)
app.include_router(operator)
app.include_router(web)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/health")
def health() -> JSONResponse:
    """Liveness: the app is up and can run a query on Postgres."""
    try:
        with psycopg.connect(get_settings().database_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error:
        return JSONResponse({"status": "error", "db": "unreachable"}, status_code=503)
    return JSONResponse({"status": "ok", "db": "ok"})
