"""Who pays a repair and whether the owner must approve it (SPEC §5, §6.3; rule 2, D16).

The model classifies the fault cause; these functions decide the rest. The DB enforces the
approval rule again (`enforce_case_transition`), and a test checks the two agree.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.models import FaultCause, Party, RepairResponsibility, TermStatus


@dataclass(frozen=True)
class PayerDecision:
    payer: Party | None  # None: a person must decide (escalate)
    rule: str  # why, for the model to explain


def decide_payer(
    cause: FaultCause,
    status: TermStatus,
    terms: RepairResponsibility | None,
    estimate_eur: int,
) -> PayerDecision:
    if status != TermStatus.stated or terms is None:
        return PayerDecision(None, "The contract does not settle who pays repairs.")
    if cause == FaultCause.unclear:
        return PayerDecision(None, "The cause of the fault is unclear, so the payer is too.")
    if cause == FaultCause.common_element:
        return PayerDecision(
            None, "Damage from a common element: the owner manages it with the community."
        )
    if cause == FaultCause.misuse:
        if terms.tenant_pays_misuse:
            return PayerDecision(Party.tenant, "Damage from misuse is paid by the tenant.")
        return PayerDecision(
            terms.default_payer, "The contract does not charge misuse to the tenant."
        )
    if cause == FaultCause.daily_wear and terms.tenant_pays_daily_wear:
        cap = terms.tenant_small_repair_cap_eur
        if cap is None:
            return PayerDecision(
                Party.tenant, "Small repairs from daily wear are paid by the tenant."
            )
        if estimate_eur <= cap:
            return PayerDecision(
                Party.tenant,
                f"Daily-wear repairs up to {cap} EUR are paid by the tenant;"
                f" this one is estimated at {estimate_eur} EUR.",
            )
        return PayerDecision(
            terms.default_payer,
            f"Daily wear, but the estimate ({estimate_eur} EUR) is above the {cap} EUR the"
            " tenant pays, so the owner pays.",
        )
    if cause == FaultCause.daily_wear:
        return PayerDecision(
            terms.default_payer, "The contract does not charge daily wear to the tenant."
        )
    return PayerDecision(
        terms.default_payer, "Repairs from age or normal deterioration are paid by the owner."
    )


def service_payer(estimate_eur: int) -> PayerDecision:
    """A paid service that is not a repair (an odd job): the contract's repair split does not
    apply, the tenant pays the catalogue price (D28)."""
    return PayerDecision(
        Party.tenant,
        f"Not a repair the contract covers: a {estimate_eur} EUR visit of up to 2 hours, paid"
        " by the tenant.",
    )


def payer_after_owner_rejection(estimate_eur: int) -> PayerDecision:
    """The owner rejected the cost of a repair the contract puts on them; the tenant chose to
    have it done anyway, paying it (D41). The team still takes it up with the owner."""
    return PayerDecision(
        Party.tenant,
        f"The owner rejected paying this repair; the tenant chose to have it done paying the "
        f"{estimate_eur} EUR estimate. The management team still takes it up with the owner.",
    )


def owner_review_allowed(payer: Party | None, reviews_so_far: int) -> bool:
    """The tenant may ask the owner once per case to pay what falls to the tenant (D28)."""
    return payer == Party.tenant and reviews_so_far == 0


def approval_required(payer: Party | None, estimate_eur: int | None, threshold_eur: int) -> bool:
    """The owner must approve a repair they pay when it costs more than they pre-authorised.
    With no estimate (an owner-arranged appliance, D34) the cost is unknown: approval needed."""
    return payer == Party.owner and (estimate_eur is None or estimate_eur > threshold_eur)
