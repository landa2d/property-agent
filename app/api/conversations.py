"""JSON API for conversations (SPEC §9). No login in V1: the demo picks a tenant.

The session (tenant and contract) is bound here, server-side, from the conversation row; the
agent never receives an id from the request body other than the conversation it continues.
Conversations are addressed by their random `public_id`, never by the sequential id, so one
conversation's address says nothing about another's (D21).
"""

from __future__ import annotations

from functools import cache
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from agent.interface import Agent, Session
from agent.loop import TurnInProgress
from app.config import get_settings
from db.conversations import start_conversation
from db.session import connect_agent, tenant_transaction

router = APIRouter(prefix="/api/conversations")


@cache
def _claude() -> Agent:
    from agent.loop import ClaudeAgent

    return ClaudeAgent()


def get_agent() -> Agent:
    """Overridden in tests (`app.dependency_overrides`)."""
    return _claude()


def _admin() -> psycopg.Connection:
    return psycopg.connect(get_settings().database_url, autocommit=True)


class NewConversation(BaseModel):
    tenant_id: str
    contract_id: str | None = None  # needed only if the tenant is on several contracts


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("", status_code=201)
def create(body: NewConversation) -> dict:
    with _admin() as admin:
        contracts = [
            r[0]
            for r in admin.execute(
                "SELECT contract_id FROM contract_tenants WHERE tenant_id = %s ORDER BY 1",
                (body.tenant_id,),
            )
        ]
    if body.contract_id is not None:
        contracts = [c for c in contracts if c == body.contract_id]
    if len(contracts) != 1:
        raise HTTPException(404 if not contracts else 400, "unknown tenant or contract")
    with connect_agent() as conn, tenant_transaction(conn, body.tenant_id, contracts[0]):
        conversation_id = start_conversation(conn, body.tenant_id, contracts[0])
        public_id = conn.execute(
            "SELECT public_id FROM conversations WHERE id = %s", (conversation_id,)
        ).fetchone()[0]
    return {"id": str(public_id), "tenant_id": body.tenant_id, "contract_id": contracts[0]}


def _session(public_id: UUID) -> Session:
    with _admin() as admin:
        row = admin.execute(
            "SELECT id, tenant_id, contract_id FROM conversations WHERE public_id = %s",
            (public_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "conversation not found")
    return Session(tenant_id=row[1], contract_id=row[2], conversation_id=row[0])


@router.post("/{public_id}/messages")
def message(public_id: UUID, body: NewMessage, agent: Annotated[Agent, Depends(get_agent)]) -> dict:
    session = _session(public_id)
    try:
        reply = agent.turn(session, body.text)
    except TurnInProgress as e:
        raise HTTPException(409, str(e)) from e
    return {"reply": reply.text, "cited_clause_ids": reply.cited_clause_ids}


@router.get("/{public_id}/trace")
def trace(public_id: UUID) -> dict:
    conversation_id = _session(public_id).conversation_id
    with _admin() as admin:
        cols = ("turn", "seq", "kind", "payload", "input_tokens", "output_tokens",
                "cache_read_tokens", "cost_usd", "latency_ms", "created_at")  # fmt: skip
        rows = admin.execute(
            f"SELECT {', '.join(cols)} FROM agent_events WHERE conversation_id = %s"
            " ORDER BY turn, seq",
            (conversation_id,),
        ).fetchall()
    events = [dict(zip(cols, r, strict=True)) for r in rows]
    for e in events:
        e["payload"].pop("detail", None)  # raw DB errors stay in the log, out of the API
        e["cost_usd"] = float(e["cost_usd"]) if e["cost_usd"] is not None else None
        e["created_at"] = e["created_at"].isoformat()
    return {"id": str(public_id), "events": events}
