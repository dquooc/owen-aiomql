"""Bind A74 candidates to a decision-scoped A63 simulation risk evaluation."""

from dataclasses import dataclass, field, replace
from datetime import timedelta, timezone
from decimal import Decimal, DecimalException
from enum import StrEnum

from .autonomous_account_state import AutonomousAccountState, derive_account_state
from .autonomous_plans import TradeAction, TradeCandidate, _exact
from .risk_evaluation import (
    AccountRiskSnapshot,
    InstrumentRiskMetadata,
    RiskDecision,
    RiskPolicy,
    RiskStatus,
    _context,
    evaluate_risk,
)
from .simulation_exposure import ExposureAssessment

__all__ = ["RiskBridgeReason", "RiskBridgeResult", "assess_candidate_risk"]


class RiskBridgeReason(StrEnum):
    WITHIN_LIMITS = "WITHIN_LIMITS"
    INVALID_BINDING = "INVALID_BINDING"
    UNSUPPORTED_CLOSE_ALLOCATION = "UNSUPPORTED_CLOSE_ALLOCATION"
    A63_REJECTED = "A63_REJECTED"
    CLOSE_VOLUME_MISMATCH = "CLOSE_VOLUME_MISMATCH"


@dataclass(frozen=True, slots=True, kw_only=True)
class RiskBridgeResult:
    """Bridge disposition and the unchanged A63 decision, when evaluated.

    The effective account records the budget actually passed to A63.
    A CLOSE_VOLUME_MISMATCH retains A63's evidence but has no approved candidate.
    """

    status: RiskStatus
    reason: RiskBridgeReason
    approved_candidate: TradeCandidate | None = None
    risk_decision: RiskDecision | None = None
    effective_account: AccountRiskSnapshot | None = None
    close_allocation_cap: Decimal | None = None
    simulation_only: bool = field(init=False, default=True)
    broker_execution_authorized: bool = field(init=False, default=False)


def assess_candidate_risk(
    *,
    candidate: TradeCandidate,
    account_state: AutonomousAccountState,
    instrument: InstrumentRiskMetadata,
    policy: RiskPolicy,
    max_account_age: timedelta,
) -> RiskBridgeResult:
    """Run A63 using explicit, bound evidence for the candidate's proposal time."""
    invalid = RiskBridgeResult(status=RiskStatus.REJECTED, reason=RiskBridgeReason.INVALID_BINDING)
    if (type(candidate) is not TradeCandidate or type(account_state) is not AutonomousAccountState
            or type(account_state.exposure) is not ExposureAssessment
            or type(account_state.account) is not AccountRiskSnapshot
            or type(instrument) is not InstrumentRiskMetadata or type(policy) is not RiskPolicy
            or account_state.simulation_only is not True or account_state.broker_execution_authorized is not False):
        return invalid

    exposure = account_state.exposure
    try:
        TradeCandidate.__post_init__(candidate)
        InstrumentRiskMetadata.__post_init__(instrument)
        RiskPolicy.__post_init__(policy)
        AccountRiskSnapshot.__post_init__(account_state.account)
        if (candidate.portfolio_before is not account_state.portfolio
                or candidate.portfolio_observed_at != exposure.portfolio_observed_at
                or candidate.portfolio_available_at != exposure.portfolio_available_at
                or _exact(instrument) != _exact(exposure.instrument)):
            return invalid
        expected = derive_account_state(
            portfolio=account_state.portfolio,
            exposure=exposure,
            budget=account_state.budget,
            decision_at=candidate.proposed_at,
            max_account_age=max_account_age,
        )
        if (_exact(account_state.account) != _exact(expected.account)
                or account_state.available_at != expected.available_at
                or account_state.available_at.tzinfo is not timezone.utc):
            return invalid
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        return invalid

    account = account_state.account
    close_quantity = candidate.desired_close_volume
    close_cap = None
    if candidate.action is TradeAction.CLOSE_FULL:
        # Same operation order as A63. Cap the independent trade budget while
        # preserving the instrument grid, existing exposure and all policy limits.
        try:
            context = _context()
            distance = context.subtract(candidate.trade.entry, candidate.trade.stop).copy_abs()
            loss = context.multiply(distance, instrument.loss_per_price_unit_per_volume)
            loss = context.multiply(loss, instrument.conversion_to_account)
            close_cap = context.multiply(loss, close_quantity)
            if close_cap < account.available_risk_budget:
                account = replace(account, available_risk_budget=close_cap)
        except (ValueError, DecimalException):
            return RiskBridgeResult(
                status=RiskStatus.REJECTED, reason=RiskBridgeReason.UNSUPPORTED_CLOSE_ALLOCATION,
            )

    decision = evaluate_risk(
        trade=candidate.trade,
        account=account,
        instrument=instrument,
        policy=policy,
        assessed_at=candidate.proposed_at,
    )
    if decision.status is RiskStatus.REJECTED:
        reason = RiskBridgeReason.A63_REJECTED
    elif close_quantity is not None and decision.simulation_volume != close_quantity:
        reason = RiskBridgeReason.CLOSE_VOLUME_MISMATCH
    else:
        reason = RiskBridgeReason.WITHIN_LIMITS

    approved = reason is RiskBridgeReason.WITHIN_LIMITS
    return RiskBridgeResult(
        status=RiskStatus.APPROVED_FOR_SIMULATION if approved else RiskStatus.REJECTED,
        reason=reason,
        approved_candidate=candidate if approved else None,
        risk_decision=decision,
        effective_account=account,
        close_allocation_cap=close_cap,
    )
