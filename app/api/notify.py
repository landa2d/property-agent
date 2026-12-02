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
from db.records import MADRID
from db.web import connect_web

log = logging.getLogger(__name__)

NOTICES = {
    ("cost", "approved"): "El propietario ha aprobado el coste de la reparación «{repair}» "
    "(caso {case}). Ya se pueden ofrecer huecos para la visita del técnico.",
    ("cost", "rejected"): "El propietario ha rechazado el coste de la reparación «{repair}» "
    "(caso {case}), que según el contrato le corresponde. El caso queda cerrado y se ha pasado "
    "al equipo de gestión, que hablará con el propietario. Si el inquilino necesita la visita "
    "ya, puede tenerla pagándola él: unos {estimate} €, solo si lo acepta.",
    ("payer", "approved"): "El propietario ha revisado quién paga la reparación «{repair}» "
    "(caso {case}) y la pagará él.",
    ("payer", "rejected"): "El propietario ha revisado quién paga la reparación «{repair}» "
    "(caso {case}) y mantiene que la paga el inquilino, como dice el contrato.",
}


def decision_notice(case_id: int) -> tuple[Session, str] | None:
    """The conversation to tell and what to tell it, from the case's latest decided approval."""
    with connect_web() as web:
        row = web.execute(
            "SELECT k.tenant_id, k.contract_id, k.conversation_id, k.category, a.kind, a.status,"
            " k.estimated_cost_eur"
            " FROM cases k JOIN LATERAL (SELECT kind, status FROM approvals WHERE case_id = k.id"
            "  AND status <> 'pending' ORDER BY decided_at DESC, id DESC LIMIT 1) a ON true"
            " WHERE k.id = %s",
            (case_id,),
        ).fetchone()
    if row is None:
        return None
    tenant, contract, conversation, category, kind, status, estimate = row
    text = NOTICES[(kind, status)].format(
        repair=CATEGORIES.get(category, category), case=case_id, estimate=estimate
    )
    return Session(tenant, contract, conversation), text


FIELD_NAMES = {
    "pets": "tener un animal",
    "subletting_and_occupants": "subarrendar o que viva más gente en la vivienda",
    "works_and_alterations": "hacer obras",
}
REQUEST_NOTICES = {
    "approved": "El propietario ha autorizado tu solicitud sobre {what}: «{request}». "
    "La autorización queda registrada; el equipo de gestión te la puede enviar por escrito.",
    "rejected": "El propietario no ha autorizado tu solicitud sobre {what}: «{request}». "
    "Se mantiene lo que dice el contrato.",
}


def request_notice(request_id: int) -> tuple[Session, str] | None:
    """The conversation to tell and what to tell it, from a decided request (D42)."""
    with connect_web() as web:
        row = web.execute(
            "SELECT tenant_id, contract_id, conversation_id, field, request, status"
            " FROM owner_requests WHERE id = %s AND status <> 'pending'",
            (request_id,),
        ).fetchone()
    if row is None:
        return None
    tenant, contract, conversation, field, request, status = row
    text = REQUEST_NOTICES[status].format(what=FIELD_NAMES[field], request=request)
    return Session(tenant, contract, conversation), text


def tell_tenant_request(agent: Agent, request_id: int) -> None:
    """Background task, as tell_tenant: never raises."""
    try:
        found = request_notice(request_id)
        if found is not None:
            agent.notify(*found)
    except Exception:
        log.exception("could not tell the tenant about request %s", request_id)


PAYER_NAMES = {"owner": "el propietario", "tenant": "tú (el inquilino)"}
HANDOFF_NOTICES = {
    ("repair", "approve"): "El equipo de gestión ha revisado tu caso «{repair}» (caso {case}): "
    "la reparación sigue adelante, la paga {payer} y el coste estimado es de unos {estimate} €. "
    "Ya se pueden ofrecer huecos para la visita del técnico.",
    ("repair", "ask_owner"): "El equipo de gestión ha pasado tu caso «{repair}» (caso {case}) "
    "al propietario, que debe aprobar un coste de unos {estimate} €. Su respuesta llegará aquí.",
    ("repair", "reject"): "El equipo de gestión ha revisado tu caso «{repair}» (caso {case}) y "
    "la reparación no sigue adelante por ahora. El caso queda cerrado.",
    ("other", "approve"): "El equipo de gestión ha respondido a lo que le pasaste el {asked}: "
    "lo ha aprobado.",
    ("other", "reject"): "El equipo de gestión ha respondido a lo que le pasaste el {asked}: "
    "no lo ha aprobado.",
    ("other", "ask_owner"): "El equipo de gestión ha pasado al propietario lo que le pasaste el "
    "{asked}. Su respuesta llegará aquí.",
    ("other", "owner_approve"): "El propietario ha respondido a lo que pasaste al equipo el "
    "{asked}: lo ha aprobado.",
    ("other", "owner_reject"): "El propietario ha respondido a lo que pasaste al equipo el "
    "{asked}: no lo ha aprobado.",
}


def handoff_notice(escalation_id: int, action: str, repair: bool) -> tuple[Session, str] | None:
    """What the team's or the owner's resolution of a hand-off tells the tenant (D43)."""
    with connect_web() as web:
        row = web.execute(
            "SELECT v.tenant_id, v.contract_id, v.id, e.created_at, e.case_id, k.category,"
            " e.payer, coalesce(e.estimate_eur, k.estimated_cost_eur)"
            " FROM escalations e JOIN conversations v ON v.id = e.conversation_id"
            " LEFT JOIN cases k ON k.id = e.case_id WHERE e.id = %s",
            (escalation_id,),
        ).fetchone()
    if row is None:
        return None
    tenant, contract, conversation, asked, case_id, category, payer, estimate = row
    text = HANDOFF_NOTICES[("repair" if repair else "other", action)].format(
        repair=CATEGORIES.get(category, category), case=case_id, estimate=estimate,
        payer=PAYER_NAMES.get(payer, payer), asked=asked.astimezone(MADRID).strftime("%d/%m %H:%M"),
    )  # fmt: skip
    return Session(tenant, contract, conversation), text


def tell_tenant_handoff(agent: Agent, escalation_id: int, action: str, repair: bool) -> None:
    """Background task, as tell_tenant: never raises."""
    try:
        found = handoff_notice(escalation_id, action, repair)
        if found is not None:
            agent.notify(*found)
    except Exception:
        log.exception("could not tell the tenant about hand-off %s", escalation_id)


def tell_tenant(agent: Agent, case_id: int) -> None:
    """Background task: never raises; a failure is logged and the case page still shows it."""
    try:
        found = decision_notice(case_id)
        if found is not None:
            agent.notify(*found)
    except Exception:
        log.exception("could not tell the tenant about case %s", case_id)
