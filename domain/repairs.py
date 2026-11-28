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


def approval_required(payer: Party | None, estimate_eur: int, threshold_eur: int) -> bool:
    """The owner must approve a repair they pay when it costs more than they pre-authorised."""
    return payer == Party.owner and estimate_eur > threshold_eur
