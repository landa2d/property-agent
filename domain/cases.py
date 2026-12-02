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
# Handed to a person is not the end: the team resolves it, and a repair may go on (D43).
FINAL_STATES = frozenset({S.cancelled, S.closed_rejected})
_EXIT = frozenset({A.agent, A.operator})  # escalate or cancel any non-final case

TRANSITIONS: dict[tuple[CaseState, CaseState], frozenset[Actor]] = {
    (S.reported, S.payer_decided): frozenset({A.agent}),
    (S.payer_decided, S.slots_offered): frozenset({A.agent}),
    (S.slots_offered, S.slots_offered): frozenset({A.agent}),  # offer more slots
    (S.slots_offered, S.confirmed): frozenset({A.agent}),
    # Above the owner's limit the owner approves the cost first; slots come after (D39).
    (S.payer_decided, S.pending_owner_approval): frozenset({A.agent}),
    # Only the owner (or an operator acting for them) decides an approval.
    (S.pending_owner_approval, S.payer_decided): frozenset({A.owner, A.operator}),
    (S.pending_owner_approval, S.closed_rejected): frozenset({A.owner, A.operator}),
    (S.confirmed, S.slots_offered): frozenset({A.agent}),  # reschedule: offer new slots
    # The tenant disputes paying: the owner reviews, then the case goes back to payer_decided
    # with the owner or still the tenant as payer (D28).
    (S.payer_decided, S.pending_owner_review): frozenset({A.agent}),
    (S.slots_offered, S.pending_owner_review): frozenset({A.agent}),
    (S.pending_owner_review, S.payer_decided): frozenset({A.owner, A.operator}),
    # A repair handed to a person goes on when the team approves it (who pays, the estimate),
    # or goes to the owner when the cost is above the owner's limit (D43).
    (S.escalated, S.payer_decided): frozenset({A.operator}),
    (S.escalated, S.pending_owner_approval): frozenset({A.operator}),
    **{
        (state, exit_state): _EXIT
        for state in S
        if state not in FINAL_STATES
        for exit_state in (S.escalated, S.cancelled)
    },
}


class InvalidTransition(Exception):
    pass


# A case for an appliance the owner arranges (D34) has no price, so until the team sets one
# (D43) it never goes down the booking path: it can only be handed to a person or cancelled.
# The DB enforces the same (0013, 0023).
OWNER_ARRANGED_EXITS = frozenset({S.escalated, S.cancelled})


def check_transition(
    from_state: CaseState, to_state: CaseState, actor: Actor, *, owner_arranged: bool = False
) -> None:
    """Raise InvalidTransition with a message the agent can act on."""
    if owner_arranged and to_state not in OWNER_ARRANGED_EXITS:
        raise InvalidTransition(
            f"The owner arranges this repair (no catalogue price): the case can only be "
            f"escalated or cancelled, not moved to '{to_state}'."
        )
    allowed = TRANSITIONS.get((from_state, to_state))
    if allowed is None:
        raise InvalidTransition(f"A case in state '{from_state}' cannot move to '{to_state}'.")
    if actor not in allowed:
        who = " or ".join(sorted(allowed))
        raise InvalidTransition(f"Only {who} can move a case from '{from_state}' to '{to_state}'.")
