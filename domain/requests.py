"""Whether the owner can be asked to allow something (D42; rule 2: code decides).

A tenant asks for a pet, to sublet or to do works. The lease either answers it (a plain yes or
no: the agent answers and cites it) or leaves it to the owner, by requiring the owner's
written consent or by not settling it. Only then does a request go to the owner.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.models import TermStatus

PERMISSION_FIELDS = ("pets", "subletting_and_occupants", "works_and_alterations")


@dataclass(frozen=True)
class Askable:
    ok: bool
    rule: str  # why, for the model to explain


def owner_can_be_asked(field: str, status: TermStatus, value: dict | None) -> Askable:
    if field not in PERMISSION_FIELDS:
        return Askable(False, "Only pets, subletting and works are permissions the owner gives.")
    if status != TermStatus.stated or value is None:
        return Askable(True, "The contract does not settle it, so the owner decides.")
    if field == "pets":
        policy = value.get("policy")
        if policy == "prohibited":
            return Askable(False, "The contract forbids pets: the answer is no; cite the clause.")
        if policy == "allowed" and not (value.get("max_pets") or value.get("species")):
            return Askable(False, "The contract allows pets without asking: answer from it.")
        if policy == "allowed":
            return Askable(
                True,
                "The contract allows pets within its limits (number, species); only what goes "
                "beyond them needs the owner. If the request is within them, answer yes instead.",
            )
        return Askable(True, "The contract requires the owner's written consent for pets.")
    if field == "subletting_and_occupants":
        if value.get("subletting") == "prohibited":
            return Askable(False, "The contract forbids subletting: the answer is no; cite it.")
        return Askable(True, "The contract requires the owner's written consent to sublet.")
    return Askable(
        True,
        "Works beyond what the contract allows without consent need the owner's written "
        "consent. If the contract allows this work without asking, answer from it instead.",
    )
