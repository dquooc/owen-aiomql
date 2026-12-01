"""Pure bridge from validated closing assumptions to an unsized A74 CLOSE_FULL."""
from dataclasses import fields, is_dataclass, replace
from decimal import Decimal, DecimalException

from .autonomous_plans import (
    DecisionKey, PlanDecision, PlanDisposition, PlanReason, StopRole, TradeAction, TradeCandidate,
)
from .exit_stop_pricing import ExitStopResult
from .risk_evaluation import ProposedTradeRisk

__all__ = ['build_exit_candidate']


def _exact(value):
    """Representation-sensitive evidence binding, not source authentication."""
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if type(value) is tuple:
        return tuple(_exact(item) for item in value)
    if is_dataclass(value):
        return (type(value), tuple((f.name, _exact(getattr(value, f.name))) for f in fields(value)))
    return value


def build_exit_candidate(pricing: ExitStopResult, *, key: DecisionKey,
                         provenance: str) -> PlanDecision:
    """Reuse exact closing evidence, full remaining quantity and recorded timing.

    Accepted constructors recheck context on a separate instance, never repair
    the caller's derived fields. No new SMA, eligibility, pricing, sizing or risk
    algorithm is added. A74 enforces CLOSE_ASSESSMENT and A68.1 support floors.
    The OPEN ledger/stop is retained unchanged; no approved quantity is invented.
    """
    if type(pricing) is not ExitStopResult or type(key) is not DecisionKey:
        raise ValueError('Invalid exit candidate data.')
    try:
        reproduced = replace(pricing)
        if _exact(pricing) != _exact(reproduced) or _exact(key) != _exact(pricing.key):
            raise ValueError('Inconsistent closing evidence.')
        position = pricing.portfolio.position
        if position is None or pricing.direction is position.direction:
            raise ValueError('Unsupported closing position.')
        trade = ProposedTradeRisk(decision=pricing.research, entry=pricing.entry,
                                  stop=pricing.assessment_stop)
        candidate = TradeCandidate(research=pricing.research, key=key, action=TradeAction.CLOSE_FULL,
            trade=trade, reference=pricing.reference, stop_role=StopRole.CLOSE_ASSESSMENT,
            desired_close_volume=position.volume, portfolio_before=pricing.portfolio,
            portfolio_observed_at=pricing.portfolio_observed_at,
            portfolio_available_at=pricing.portfolio_available_at,
            proposed_at=pricing.proposed_at, provenance=provenance)
        return PlanDecision(disposition=PlanDisposition.CANDIDATE,
            reason=PlanReason.UNASSESSED_CANDIDATE, research=pricing.research,
            key=key, candidate=candidate)
    except (ValueError, TypeError, AttributeError, DecimalException):
        raise ValueError('Invalid exit candidate data.') from None
