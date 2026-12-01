"""Pure bridge from validated A75.2 pricing to unsized A74 OPEN candidates."""
from dataclasses import fields, is_dataclass, replace
from datetime import datetime
from decimal import Decimal, DecimalException

from .autonomous_plans import (
    DecisionKey, PlanDecision, PlanDisposition, PlanReason, StopRole, TradeAction, TradeCandidate,
)
from .entry_stop_pricing import EntryStopResult
from .risk_evaluation import ProposedTradeRisk
from .strategy_signals import Signal

__all__ = ['build_entry_candidate']


def _exact(value):
    """Binding equality retains Decimal representation; it is not authentication."""
    if type(value) is Decimal:
        return (Decimal, value.as_tuple())
    if type(value) is tuple:
        return tuple(_exact(item) for item in value)
    if is_dataclass(value):
        return (type(value), tuple((f.name, _exact(getattr(value, f.name))) for f in fields(value)))
    return value


def build_entry_candidate(pricing: EntryStopResult, *, key: DecisionKey,
                          portfolio_observed_at: datetime, portfolio_available_at: datetime,
                          provenance: str) -> PlanDecision:
    """Adapt supplied pricing evidence, retaining A74's caller timing assertions.

    Validate a separate instance through the accepted A75.2 constructor: its
    derived fields must match, never be repaired on the caller's frozen object.
    No SMA, eligibility, stop or risk algorithm is implemented here. A74 owns
    key/action/reference/portfolio binding and A68.1 observation support floors.
    """
    if type(pricing) is not EntryStopResult or type(key) is not DecisionKey:
        raise ValueError('Invalid entry candidate data.')
    try:
        reproduced = replace(pricing)
        if _exact(pricing) != _exact(reproduced):
            raise ValueError('Inconsistent pricing evidence.')
        actions = {Signal.BUY: TradeAction.OPEN_LONG, Signal.SELL: TradeAction.OPEN_SHORT}
        action = actions.get(pricing.direction)
        if action is None:
            raise ValueError('Unsupported entry direction.')
        trade = ProposedTradeRisk(decision=pricing.research, entry=pricing.entry,
                                  stop=pricing.protective_stop)
        candidate = TradeCandidate(research=pricing.research, key=key, action=action,
            trade=trade, reference=pricing.reference, stop_role=StopRole.OPEN_PROTECTIVE,
            desired_close_volume=None, portfolio_before=pricing.portfolio,
            portfolio_observed_at=portfolio_observed_at, portfolio_available_at=portfolio_available_at,
            proposed_at=pricing.proposed_at, provenance=provenance)
        return PlanDecision(disposition=PlanDisposition.CANDIDATE,
            reason=PlanReason.UNASSESSED_CANDIDATE, research=pricing.research,
            key=key, candidate=candidate)
    except (ValueError, TypeError, AttributeError, DecimalException):
        raise ValueError('Invalid entry candidate data.') from None
