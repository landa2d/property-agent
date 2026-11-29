"""Repair case state machine (SPEC §5, D5, D13).

Code decides which transitions are allowed and who may make them. The same table lives in
`case_state_transitions` (migration 0002), where a trigger enforces it for every role; a test
keeps the two identical.
"""

from enum import StrEnum


class CaseState(StrEnum):
    reported = "reported"
    payer_decided = "payer_decided"
    slots_offered = "slots_offered"
    pending_owner_approval = "pending_owner_approval"
    pending_owner_review = "pending_owner_review"  # the tenant asked the owner to pay instead
    confirmed = "confirmed"
    escalated = "escalated"
    cancelled = "cancelled"
    closed_rejected = "closed_rejected"


class Actor(StrEnum):
    agent = "agent"
    owner = "owner"
    operator = "operator"


S, A = CaseState, Actor
FINAL_STATES = frozenset({S.escalated, S.cancelled, S.closed_rejected})
_EXIT = frozenset({A.agent, A.operator})  # escalate or cancel any non-final case

TRANSITIONS: dict[tuple[CaseState, CaseState], frozenset[Actor]] = {
    (S.reported, S.payer_decided): frozenset({A.agent}),
    (S.payer_decided, S.slots_offered): frozenset({A.agent}),
    (S.slots_offered, S.slots_offered): frozenset({A.agent}),  # offer more slots
    (S.slots_offered, S.pending_owner_approval): frozenset({A.agent}),
    (S.slots_offered, S.confirmed): frozenset({A.agent}),  # no approval needed
    # Only the owner (or an operator acting for them) decides an approval.
    (S.pending_owner_approval, S.confirmed): frozenset({A.owner, A.operator}),
    (S.pending_owner_approval, S.closed_rejected): frozenset({A.owner, A.operator}),
    (S.confirmed, S.slots_offered): frozenset({A.agent}),  # reschedule: offer new slots
    # The tenant disputes paying: the owner reviews, then the case goes back to payer_decided
    # with the owner or still the tenant as payer (D28).
    (S.payer_decided, S.pending_owner_review): frozenset({A.agent}),
    (S.slots_offered, S.pending_owner_review): frozenset({A.agent}),
    (S.pending_owner_review, S.payer_decided): frozenset({A.owner, A.operator}),
    **{
        (state, exit_state): _EXIT
        for state in S
        if state not in FINAL_STATES
        for exit_state in (S.escalated, S.cancelled)
    },
}


class InvalidTransition(Exception):
    pass


def check_transition(from_state: CaseState, to_state: CaseState, actor: Actor) -> None:
    """Raise InvalidTransition with a message the agent can act on."""
    allowed = TRANSITIONS.get((from_state, to_state))
    if allowed is None:
        raise InvalidTransition(f"A case in state '{from_state}' cannot move to '{to_state}'.")
    if actor not in allowed:
        who = " or ".join(sorted(allowed))
        raise InvalidTransition(f"Only {who} can move a case from '{from_state}' to '{to_state}'.")
