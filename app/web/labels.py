"""Tenant-facing labels for the chat screen (Spanish, D12)."""

CASE_STATES = {
    "reported": "Aviso recibido",
    "payer_decided": "Responsable decidido",
    "slots_offered": "Citas ofrecidas",
    "pending_owner_approval": "Esperando al propietario",
    "pending_owner_review": "El propietario está revisando quién paga",
    "confirmed": "Visita confirmada",
    "escalated": "En manos del equipo",
    "cancelled": "Anulado",
    "closed_rejected": "Rechazado por el propietario",
}

CATEGORIES = {
    "dripping_tap": "Grifo que gotea",
    "blocked_drain": "Atasco",
    "pipe_leak": "Fuga de tubería",
    "boiler_fault": "Avería de caldera",
    "boiler_replacement": "Cambio de caldera",
    "radiator": "Radiador",
    "socket_or_switch": "Enchufe o interruptor",
    "breaker_panel": "Cuadro eléctrico",
    "washing_machine": "Lavadora",
    "fridge": "Frigorífico",
    "door_lock": "Cerradura",
    "roller_blind": "Persiana",
    "cabinet_door": "Puerta de armario",
    "odd_job": "Manitas (trabajo no incluido)",
    "other_appliance": "Electrodoméstico del piso",
}

PAYERS = {"owner": "el propietario", "tenant": "tú"}

APPROVALS = {"pending": "pendiente", "approved": "aprobada", "rejected": "rechazada"}
REVIEWS = {"pending": "pendiente", "approved": "paga el propietario", "rejected": "pagas tú"}

# What the tenant sees while the agent works: one line per logged step.
STEPS = {
    "get_contract_terms": "Consultando tu contrato",
    "get_clause": "Leyendo una cláusula",
    "escalate": "Pasando la consulta a una persona del equipo",
    "open_case": "Abriendo el aviso de avería",
    "set_fault_cause": "Decidiendo quién paga, según tu contrato",
    "find_slots": "Buscando citas con técnicos",
    "book_slot": "Reservando la cita",
    "request_owner_approval": "Pidiendo la aprobación del propietario",
    "tenant_pays_instead": "Preparando la visita a tu cargo",
    "ask_owner_permission": "Enviando tu solicitud al propietario",
    "ask_owner_to_review": "Pasando tu petición al propietario",
    "reschedule_booking": "Cambiando la cita",
    "cancel_case": "Anulando el aviso",
}
THINKING = "Pensando"
STEP_FAILED = "Un paso no salió; el asistente lo tiene en cuenta"
CHECKING = "Revisando la respuesta"


def step(kind: str, payload: dict) -> str:
    if kind == "model_call":
        return THINKING
    if kind == "tool_call":
        return STEPS.get(payload.get("tool", ""), "Trabajando")
    if kind == "tool_error":
        return STEP_FAILED
    return CHECKING
