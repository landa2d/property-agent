"""Tell the tenant when the owner answers (D38).

The owner decides on the operator screen, the case page or the API; the tenant is not in the
conversation at that moment. Once the decision is committed, a notice built here by code (never
by the model) goes into the case's conversation as a system message, and the agent writes the
tenant a reply from the case as it now stands. It runs after the response is sent.
"""

from __future__ import annotations

import logging

from agent.interface import Agent, Session
from app.web.labels import CATEGORIES
from db.web import connect_web

log = logging.getLogger(__name__)

NOTICES = {
    ("cost", "approved"): "El propietario ha aprobado el coste de la reparación «{repair}» "
    "(caso {case}). La visita queda confirmada.",
    ("cost", "rejected"): "El propietario ha rechazado el coste de la reparación «{repair}» "
    "(caso {case}). El caso queda cerrado y el hueco que estaba reservado se libera.",
    ("payer", "approved"): "El propietario ha revisado quién paga la reparación «{repair}» "
    "(caso {case}) y la pagará él.",
    ("payer", "rejected"): "El propietario ha revisado quién paga la reparación «{repair}» "
    "(caso {case}) y mantiene que la paga el inquilino, como dice el contrato.",
}


def decision_notice(case_id: int) -> tuple[Session, str] | None:
    """The conversation to tell and what to tell it, from the case's latest decided approval."""
    with connect_web() as web:
        row = web.execute(
            "SELECT k.tenant_id, k.contract_id, k.conversation_id, k.category, a.kind, a.status"
            " FROM cases k JOIN LATERAL (SELECT kind, status FROM approvals WHERE case_id = k.id"
            "  AND status <> 'pending' ORDER BY decided_at DESC, id DESC LIMIT 1) a ON true"
            " WHERE k.id = %s",
            (case_id,),
        ).fetchone()
    if row is None:
        return None
    tenant, contract, conversation, category, kind, status = row
    text = NOTICES[(kind, status)].format(repair=CATEGORIES.get(category, category), case=case_id)
    return Session(tenant, contract, conversation), text


def tell_tenant(agent: Agent, case_id: int) -> None:
    """Background task: never raises; a failure is logged and the case page still shows it."""
    try:
        found = decision_notice(case_id)
        if found is not None:
            agent.notify(*found)
    except Exception:
        log.exception("could not tell the tenant about case %s", case_id)
