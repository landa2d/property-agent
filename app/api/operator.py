"""Operator endpoints (SPEC §9): act as the owner on approval requests, see escalations.

Not agent tools: owner decisions never come from the model (D5, D6). No login in V1; the app is
bound to localhost (D21). Lists read through the read-only web role; only the owner decision
writes, on the admin role (D26).
"""

from __future__ import annotations

from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel

from agent.interface import Agent
from app.api.conversations import get_agent
from app.api.notify import tell_tenant
from app.config import get_settings
from db.approvals import decide_approval
from db.requests import decide_request
from db.web import connect_web
from domain.cases import InvalidTransition

router = APIRouter(prefix="/api/operator")


def _admin() -> psycopg.Connection:
    return psycopg.connect(get_settings().database_url, autocommit=True)


class Decision(BaseModel):
    decision: Literal["approved", "rejected"]


@router.get("/approvals")
def approvals() -> list[dict]:
    with connect_web() as web:
        rows = web.execute(
            "SELECT a.id, a.case_id, k.category, a.amount_eur, p.approval_threshold_eur,"
            " p.address, o.name, a.created_at, a.kind, a.reason"
            " FROM approvals a JOIN cases k ON k.id = a.case_id"
            " JOIN contracts c ON c.id = k.contract_id JOIN properties p ON p.id = c.property_id"
            " JOIN owners o ON o.id = a.owner_id"
            " WHERE a.status = 'pending' AND k.state ="
            " CASE a.kind WHEN 'cost' THEN 'pending_owner_approval' ELSE 'pending_owner_review' END"
            " ORDER BY a.created_at"
        ).fetchall()
    keys = ("id", "case_id", "category", "amount_eur", "threshold_eur", "address", "owner")
    return [
        {**dict(zip(keys, r[:7], strict=True)), "requested_at": r[7].isoformat(),
         "kind": r[8], "reason": r[9]}
        for r in rows
    ]  # fmt: skip


@router.post("/approvals/{approval_id}")
def decide(
    approval_id: int, body: Decision, background: BackgroundTasks,
    agent: Annotated[Agent, Depends(get_agent)],
) -> dict:  # fmt: skip
    result = apply_decision(approval_id, body.decision)
    background.add_task(tell_tenant, agent, result["case_id"])  # D38
    return result


def apply_decision(approval_id: int, decision: Literal["approved", "rejected"]) -> dict:
    """The owner's decision, made by the operator (API and screen). 409 if it cannot apply."""
    with _admin() as admin:
        try:
            with admin.transaction():
                case_id = decide_approval(admin, approval_id, decision)
        except ValueError as e:  # unknown or already decided
            raise HTTPException(409, str(e)) from e
        except InvalidTransition as e:  # the case moved on (e.g. the tenant cancelled it)
            raise HTTPException(409, str(e)) from e
        except psycopg.errors.RaiseException as e:  # a DB rule refused it (D28 review I2)
            raise HTTPException(409, e.diag.message_primary or "refused by a DB rule") from e
        state = admin.execute("SELECT state FROM cases WHERE id = %s", (case_id,)).fetchone()[0]
    return {"approval_id": approval_id, "case_id": case_id, "case_state": state}


def apply_request_decision(request_id: int, decision: Literal["approved", "rejected"]) -> dict:
    """The owner's answer to a tenant's request (D42). 409 if it cannot apply."""
    with _admin() as admin:
        try:
            with admin.transaction():
                decide_request(admin, request_id, decision)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
    return {"request_id": request_id, "status": decision}


@router.get("/escalations")
def escalations() -> list[dict]:
    with connect_web() as web:
        rows = web.execute(
            "SELECT e.id, e.reason, e.case_id, e.created_at, v.public_id, t.name, v.contract_id"
            " FROM escalations e JOIN conversations v ON v.id = e.conversation_id"
            " JOIN tenants t ON t.id = v.tenant_id"
            " WHERE e.status = 'open' ORDER BY e.created_at"
        ).fetchall()
    return [
        {"id": r[0], "reason": r[1], "case_id": r[2], "created_at": r[3].isoformat(),
         "conversation": str(r[4]), "tenant": r[5], "contract_id": r[6]}
        for r in rows
    ]  # fmt: skip
